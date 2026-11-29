document.addEventListener('DOMContentLoaded', function () {
    const wechatBtn = document.querySelector('.share-btn.wechat');
    const copyBtn = document.querySelector('.share-btn.copy');
    const nativeBtn = document.querySelector('.share-btn.native');
    const modal = document.querySelector('.modal-overlay');
    const modalClose = document.querySelector('.modal-close');
    const qrcodeImg = document.querySelector('.qrcode-img');
    const toast = document.querySelector('.copy-toast');

    function getShareData() {
        const titleEl = document.querySelector('.post-header h1');
        return {
            title: titleEl ? titleEl.textContent.trim() : document.title,
            url: window.location.href
        };
    }

    function showCopyToast() {
        if (window.showAppToast) {
            window.showAppToast('链接已复制');
            return;
        }
        if (!toast) return;
        toast.classList.add('show');
        setTimeout(function () {
            toast.classList.remove('show');
        }, 2000);
    }

    async function copyCurrentUrl() {
        await navigator.clipboard.writeText(window.location.href);
        showCopyToast();
    }

    // iOS 27 / Safari：直接调起系统分享面板（AirDrop / 微信 / 备忘录等）。
    // 不支持 Web Share 的桌面浏览器保持隐藏，继续用微博 / 微信 / 复制。
    if (nativeBtn && typeof navigator.share === 'function') {
        nativeBtn.hidden = false;
        nativeBtn.addEventListener('click', async function (event) {
            event.preventDefault();
            try {
                await navigator.share(getShareData());
            } catch (error) {
                if (error && error.name === 'AbortError') return;
                try {
                    await copyCurrentUrl();
                } catch (copyError) {
                    console.error('Failed to share or copy:', copyError);
                }
            }
        });
    }

    if (wechatBtn && modal) {
        wechatBtn.addEventListener('click', async function (e) {
            e.preventDefault();
            const url = window.location.href;
            try {
                const data = await AppHttp.json(`/api/share/qrcode?url=${encodeURIComponent(url)}`, { silent: true });
                if (data.qrcode) {
                    qrcodeImg.src = data.qrcode;
                    modal.classList.add('active');
                }
            } catch (error) {
                console.error('Failed to generate QR code:', error);
            }
        });
    }

    if (modalClose) {
        modalClose.addEventListener('click', function () {
            modal.classList.remove('active');
        });
    }

    if (modal) {
        modal.addEventListener('click', function (e) {
            if (e.target === modal) {
                modal.classList.remove('active');
            }
        });
    }

    if (copyBtn) {
        copyBtn.addEventListener('click', async function (e) {
            e.preventDefault();
            try {
                await copyCurrentUrl();
            } catch (error) {
                console.error('Failed to copy:', error);
            }
        });
    }
});
