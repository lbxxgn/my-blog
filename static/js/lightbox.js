/**
 * 图片灯箱（图片查看器）
 *
 * 设计目标：
 *   1. 丝滑：从缩略图位置放大展开 / 关闭时缩回原位（FLIP），切换图片有方向感，
 *      先展示页面已缓存的缩略图，再无缝叠上高清图。
 *   2. 好操作：滚轮 / 双指缩放、双击放大、拖动平移、手机左右滑动切换、
 *      键盘 ← → / Esc / +/- / 0、底部胶片条快速跳转。
 *   3. 好看：毛玻璃顶栏、底部胶片条、缩放控件、原图切换、下载、全屏。
 *   4. 无障碍：对话框语义、焦点圈定、Esc 关闭、还原焦点、屏幕阅读器计数播报。
 *
 * 依赖：可选的 window.AppHttp（统一请求封装）与 window.showAppToast。
 * 页面上 .post-content 内的图片会自动收集；带 data-no-lightbox 的图片会跳过。
 */
(function () {
    'use strict';

    var ICONS = {
        close: '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M6.5 6.5l11 11M17.5 6.5l-11 11"/></svg>',
        prev: '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M14.5 5.5L8 12l6.5 6.5"/></svg>',
        next: '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M9.5 5.5L16 12l-6.5 6.5"/></svg>',
        original: '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><rect x="3.5" y="5" width="17" height="14" rx="2.5"/><circle cx="8.7" cy="10" r="1.3"/><path d="M4.5 16.5l4.4-4.2 3.4 3.3 2.6-2.5 4.6 4"/></svg>',
        download: '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M12 4v10.5"/><path d="M7.8 10.5L12 14.7l4.2-4.2"/><path d="M5 19.5h14"/></svg>',
        fullscreen: '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M4 9V4.8A.8.8 0 0 1 4.8 4H9"/><path d="M15 4h4.2a.8.8 0 0 1 .8.8V9"/><path d="M20 15v4.2a.8.8 0 0 1-.8.8H15"/><path d="M9 20H4.8a.8.8 0 0 1-.8-.8V15"/></svg>',
        zoomIn: '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M12 6.5v11M6.5 12h11"/></svg>',
        zoomOut: '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M6.5 12h11"/></svg>'
    };

    var images = [];
    var currentIndex = 0;
    var isOpen = false;
    var overlay = null;
    var el = {};
    var zoom = 1;
    var panX = 0;
    var panY = 0;
    var maxZoom = 4;
    var baseW = 0;
    var baseH = 0;
    var naturalW = 0;
    var naturalH = 0;
    var loadToken = 0;
    var showingOriginal = false;
    var originalUrl = '';
    var toggleBusy = false;
    var triggerEl = null;
    var previousFocus = null;
    var scrollLockY = 0;
    var scrollLocked = false;
    var transformTimer = 0;
    var spinnerTimer = 0;
    var hintTimer = 0;
    var toastTimer = 0;
    var ghost = null;
    var mediaAnim = null;
    var gesture = null;
    var pinch = null;
    var pointers = [];
    var lastTap = { time: 0, x: 0, y: 0 };
    var lastTouchAt = 0;
    var touchLike = false;
    var reduceMotion = false;

    try {
        reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    } catch (error) {
        reduceMotion = false;
    }

    function clamp(value, min, max) {
        return Math.min(max, Math.max(min, value));
    }

    function toNumber(value, fallback) {
        var parsed = parseInt(value, 10);
        return isNaN(parsed) ? fallback : parsed;
    }

    function toast(message, type) {
        if (!el.toast) {
            if (window.showAppToast) {
                window.showAppToast(message, type || 'success');
            }
            return;
        }
        el.toast.textContent = message;
        el.toast.classList.toggle('is-error', type === 'error');
        el.toast.classList.add('is-visible');
        window.clearTimeout(toastTimer);
        toastTimer = window.setTimeout(function () {
            el.toast.classList.remove('is-visible');
        }, 2200);
    }

    function hideToast() {
        window.clearTimeout(toastTimer);
        if (el.toast) {
            el.toast.classList.remove('is-visible');
        }
    }

    /* ---------------------------------------------------------------------
     * DOM 构建
     * ------------------------------------------------------------------- */

    function createLightbox() {
        if (overlay) {
            return;
        }

        overlay = document.createElement('div');
        overlay.className = 'lightbox-overlay';
        overlay.setAttribute('role', 'dialog');
        overlay.setAttribute('aria-modal', 'true');
        overlay.setAttribute('aria-label', '图片预览');
        overlay.setAttribute('aria-hidden', 'true');
        overlay.setAttribute('tabindex', '-1');
        overlay.innerHTML = [
            '<div class="lightbox-backdrop" aria-hidden="true"></div>',
            '<div class="lightbox-stage">',
            '  <div class="lightbox-frame">',
            '    <div class="lightbox-media">',
            '      <img class="lightbox-img lightbox-img--base" alt="" decoding="async" draggable="false">',
            '      <img class="lightbox-img lightbox-img--hi" alt="" decoding="async" draggable="false">',
            '    </div>',
            '  </div>',
            '  <div class="lightbox-spinner" role="status" aria-label="高清图片加载中"><span></span></div>',
            '  <div class="lightbox-error" hidden>图片加载失败</div>',
            '</div>',
            '<div class="lightbox-chrome">',
            '  <div class="lightbox-topbar">',
            '    <div class="lightbox-heading">',
            '      <span class="lightbox-counter" aria-live="polite"></span>',
            '      <span class="lightbox-resolution"></span>',
            '    </div>',
            '    <div class="lightbox-actions" role="group" aria-label="图片操作">',
            '      <button type="button" class="lightbox-btn lightbox-original-btn" aria-label="查看原图" aria-pressed="false" title="查看原图">' + ICONS.original + '<span class="lightbox-btn-label">原图</span></button>',
            '      <button type="button" class="lightbox-btn lightbox-download-btn" aria-label="下载图片" title="下载图片">' + ICONS.download + '</button>',
            '      <button type="button" class="lightbox-btn lightbox-fullscreen-btn" aria-label="全屏查看" title="全屏查看">' + ICONS.fullscreen + '</button>',
            '      <button type="button" class="lightbox-btn lightbox-close-btn" aria-label="关闭预览（Esc）" title="关闭（Esc）">' + ICONS.close + '</button>',
            '    </div>',
            '  </div>',
            '  <button type="button" class="lightbox-nav lightbox-prev" aria-label="上一张（←）" title="上一张（←）">' + ICONS.prev + '</button>',
            '  <button type="button" class="lightbox-nav lightbox-next" aria-label="下一张（→）" title="下一张（→）">' + ICONS.next + '</button>',
            '  <div class="lightbox-footer">',
            '    <div class="lightbox-caption" hidden></div>',
            '    <div class="lightbox-filmstrip" role="group" aria-label="图片列表"></div>',
            '  </div>',
            '  <div class="lightbox-zoom-controls" role="group" aria-label="缩放">',
            '    <button type="button" class="lightbox-zoom-btn lightbox-zoom-out" aria-label="缩小">' + ICONS.zoomOut + '</button>',
            '    <button type="button" class="lightbox-zoom-value" aria-label="恢复原始大小" title="恢复原始大小（0）">100%</button>',
            '    <button type="button" class="lightbox-zoom-btn lightbox-zoom-in" aria-label="放大">' + ICONS.zoomIn + '</button>',
            '  </div>',
            '  <div class="lightbox-hint" aria-hidden="true"></div>',
            '</div>',
            '<div class="lightbox-toast" role="status" aria-live="polite"></div>'
        ].join('');

        document.body.appendChild(overlay);

        el.backdrop = overlay.querySelector('.lightbox-backdrop');
        el.stage = overlay.querySelector('.lightbox-stage');
        el.frame = overlay.querySelector('.lightbox-frame');
        el.media = overlay.querySelector('.lightbox-media');
        el.baseImg = overlay.querySelector('.lightbox-img--base');
        el.hiImg = overlay.querySelector('.lightbox-img--hi');
        el.spinner = overlay.querySelector('.lightbox-spinner');
        el.error = overlay.querySelector('.lightbox-error');
        el.counter = overlay.querySelector('.lightbox-counter');
        el.resolution = overlay.querySelector('.lightbox-resolution');
        el.caption = overlay.querySelector('.lightbox-caption');
        el.filmstrip = overlay.querySelector('.lightbox-filmstrip');
        el.hint = overlay.querySelector('.lightbox-hint');
        el.toast = overlay.querySelector('.lightbox-toast');
        el.closeBtn = overlay.querySelector('.lightbox-close-btn');
        el.prevBtn = overlay.querySelector('.lightbox-prev');
        el.nextBtn = overlay.querySelector('.lightbox-next');
        el.originalBtn = overlay.querySelector('.lightbox-original-btn');
        el.downloadBtn = overlay.querySelector('.lightbox-download-btn');
        el.fullscreenBtn = overlay.querySelector('.lightbox-fullscreen-btn');
        el.zoomOutBtn = overlay.querySelector('.lightbox-zoom-out');
        el.zoomInBtn = overlay.querySelector('.lightbox-zoom-in');
        el.zoomValue = overlay.querySelector('.lightbox-zoom-value');

        if (!document.fullscreenEnabled || !overlay.requestFullscreen) {
            el.fullscreenBtn.hidden = true;
        }

        bindEvents();
    }

    function bindEvents() {
        el.closeBtn.addEventListener('click', closeLightbox);
        el.prevBtn.addEventListener('click', function () { navigate(-1); });
        el.nextBtn.addEventListener('click', function () { navigate(1); });
        el.originalBtn.addEventListener('click', toggleOriginal);
        el.downloadBtn.addEventListener('click', downloadCurrent);
        el.fullscreenBtn.addEventListener('click', toggleFullscreen);
        el.zoomInBtn.addEventListener('click', function () { zoomTo(zoom * 1.6, null, true); });
        el.zoomOutBtn.addEventListener('click', function () { zoomTo(zoom / 1.6, null, true); });
        el.zoomValue.addEventListener('click', function () { resetZoom(true); });

        el.filmstrip.addEventListener('click', function (event) {
            var thumb = event.target.closest('.lightbox-thumb');
            if (!thumb) {
                return;
            }
            var target = toNumber(thumb.dataset.index, currentIndex);
            if (target !== currentIndex) {
                navigateTo(target);
            }
        });

        overlay.addEventListener('click', function (event) {
            if (event.target === el.backdrop || event.target === el.stage) {
                closeLightbox();
            }
        });

        el.frame.addEventListener('dblclick', function (event) {
            event.preventDefault();
            // 触摸端的双击已由 handleTouchTap 处理，避免重复触发一次缩放
            if (Date.now() - lastTouchAt < 500) {
                return;
            }
            toggleZoomAt(event.clientX, event.clientY);
        });

        el.stage.addEventListener('wheel', onWheel, { passive: false });
        el.stage.addEventListener('pointerdown', onPointerDown);
        window.addEventListener('pointermove', onPointerMove, { passive: false });
        window.addEventListener('pointerup', onPointerUp);
        window.addEventListener('pointercancel', onPointerUp);
        el.stage.addEventListener('contextmenu', function (event) {
            if (zoom > 1.02) {
                event.preventDefault();
            }
        });

        el.baseImg.addEventListener('load', onBaseImageLoad);
        el.baseImg.addEventListener('error', onImageError);

        document.addEventListener('keydown', onKeyDown, true);
        document.addEventListener('fullscreenchange', onFullscreenChange);
        window.addEventListener('resize', onViewportChange);
        window.addEventListener('orientationchange', onViewportChange);
    }

    /* ---------------------------------------------------------------------
     * 收集与绑定页面图片
     * ------------------------------------------------------------------- */

    function collectImages() {
        var postContent = document.querySelector('.post-content');
        if (!postContent) {
            images = [];
            return;
        }

        images = [];
        postContent.querySelectorAll('img').forEach(function (img) {
            if (img.dataset.noLightbox === '1') {
                return;
            }
            if (img.closest('a')) {
                return;
            }
            if (img.classList.contains('emoji') || img.closest('.emoji')) {
                return;
            }
            var src = img.currentSrc || img.src || '';
            if (!src || src.indexOf('data:') === 0 || src.indexOf('blob:') === 0) {
                return;
            }
            var width = img.naturalWidth || toNumber(img.getAttribute('width'), 0);
            var height = img.naturalHeight || toNumber(img.getAttribute('height'), 0);
            // 图标、表情等小图不进入灯箱
            if (width > 0 && height > 0 && width < 120 && height < 120) {
                return;
            }
            img.dataset.lightboxIndex = String(images.length);
            if (!img.hasAttribute('tabindex')) {
                img.setAttribute('tabindex', '0');
            }
            if (!img.hasAttribute('role')) {
                img.setAttribute('role', 'button');
            }
            img.setAttribute('aria-haspopup', 'dialog');
            images.push({
                src: src,
                alt: (img.alt || '').trim(),
                element: img,
                naturalWidth: img.naturalWidth || 0,
                naturalHeight: img.naturalHeight || 0
            });
        });
    }

    function addImageClickHandlers() {
        var postContent = document.querySelector('.post-content');
        if (!postContent) {
            return;
        }

        postContent.addEventListener('keydown', function (event) {
            if (event.key !== 'Enter' && event.key !== ' ' && event.key !== 'Spacebar') {
                return;
            }
            var img = event.target.closest('img');
            if (!img || img.dataset.lightboxIndex === undefined) {
                return;
            }
            event.preventDefault();
            img.click();
        });

        postContent.addEventListener('click', function (event) {
            var img = event.target.closest('img');
            if (!img) {
                return;
            }
            if (img.dataset.noLightbox === '1' || img.closest('a')) {
                return;
            }
            var index = parseInt(img.dataset.lightboxIndex, 10);
            if (isNaN(index)) {
                collectImages();
                index = parseInt(img.dataset.lightboxIndex, 10);
            }
            if (isNaN(index) || !images[index]) {
                return;
            }
            var item = images[index];
            if (item && item.element) {
                item.src = item.element.currentSrc || item.element.src || item.src;
                item.alt = (item.element.alt || '').trim();
                item.naturalWidth = item.element.naturalWidth || 0;
                item.naturalHeight = item.element.naturalHeight || 0;
            }
            event.preventDefault();
            openLightbox(index, img);
        });
    }

    /* ---------------------------------------------------------------------
     * 打开 / 关闭
     * ------------------------------------------------------------------- */

    function openLightbox(index, trigger) {
        if (!images.length) {
            collectImages();
        }
        if (!images.length) {
            return;
        }

        createLightbox();

        currentIndex = clamp(index, 0, images.length - 1);
        triggerEl = trigger || images[currentIndex].element || null;
        previousFocus = triggerEl || document.activeElement;

        isOpen = true;
        hideError();
        hideHint();
        overlay.classList.remove('chrome-hidden');
        overlay.classList.add('active');
        overlay.setAttribute('aria-hidden', 'false');
        overlay.classList.toggle('is-single', images.length <= 1);
        lockScroll();

        buildFilmstrip();
        renderCurrent();

        window.requestAnimationFrame(function () {
            animateOpen();
            focusElement(overlay);
            showHintOnce();
        });
    }

    function closeLightbox() {
        if (!isOpen) {
            return;
        }
        isOpen = false;
        loadToken += 1;
        window.clearTimeout(spinnerTimer);
        hideSpinner();
        hideHint();
        hideToast();
        if (document.fullscreenElement && document.exitFullscreen) {
            try {
                document.exitFullscreen();
            } catch (error) {
                // 忽略退出全屏失败
            }
        }
        resetPointers();
        overlay.classList.remove('is-zoomed');
        overlay.classList.remove('active');

        var frameRect = el.frame.getBoundingClientRect();
        var sourceRect = getTriggerRect();
        var duration = reduceMotion ? 0 : 380;

        if (!reduceMotion) {
            if (sourceRect) {
                var fromX = sourceRect.left + sourceRect.width / 2 - (frameRect.left + frameRect.width / 2);
                var fromY = sourceRect.top + sourceRect.height / 2 - (frameRect.top + frameRect.height / 2);
                var scaleX = sourceRect.width / Math.max(1, frameRect.width);
                var scaleY = sourceRect.height / Math.max(1, frameRect.height);
                el.frame.style.transition = 'transform ' + duration + 'ms cubic-bezier(.22,1,.36,1), opacity 240ms ease';
                el.frame.style.transform = 'translate3d(' + fromX + 'px,' + fromY + 'px,0) scale(' + scaleX + ',' + scaleY + ')';
                el.frame.style.opacity = '0.35';
            } else {
                el.frame.style.transition = 'transform ' + duration + 'ms cubic-bezier(.22,1,.36,1), opacity 240ms ease';
                el.frame.style.transform = 'scale(.94)';
                el.frame.style.opacity = '0';
            }
        }

        window.setTimeout(function () {
            if (isOpen) {
                return;
            }
            overlay.setAttribute('aria-hidden', 'true');
            el.frame.style.transition = '';
            el.frame.style.transform = '';
            el.frame.style.opacity = '';
            clearGhost();
            cancelMediaAnimation();
            el.baseImg.removeAttribute('src');
            el.hiImg.removeAttribute('src');
            el.hiImg.classList.remove('is-visible');
            zoom = 1;
            panX = 0;
            panY = 0;
            unlockScroll();
            restoreFocus();
        }, duration);
    }

    function getTriggerRect() {
        if (triggerEl && triggerEl.isConnected) {
            var rect = triggerEl.getBoundingClientRect();
            if (rect.width > 8 && rect.height > 8) {
                return rect;
            }
        }
        return null;
    }

    function restoreFocus() {
        if (previousFocus && previousFocus.isConnected && typeof previousFocus.focus === 'function') {
            try {
                previousFocus.focus({ preventScroll: true });
            } catch (error) {
                previousFocus.focus();
            }
        }
        previousFocus = null;
    }

    function lockScroll() {
        if (scrollLocked) {
            return;
        }
        scrollLocked = true;
        scrollLockY = window.scrollY || window.pageYOffset || 0;
        var scrollbar = window.innerWidth - document.documentElement.clientWidth;
        document.body.style.top = '-' + scrollLockY + 'px';
        if (scrollbar > 0) {
            document.body.style.paddingRight = scrollbar + 'px';
        }
        document.body.classList.add('lightbox-open');
    }

    function unlockScroll() {
        if (!scrollLocked) {
            return;
        }
        scrollLocked = false;
        document.body.classList.remove('lightbox-open');
        document.body.style.top = '';
        document.body.style.paddingRight = '';
        window.scrollTo(0, scrollLockY);
    }

    function animateOpen() {
        if (!isOpen) {
            return;
        }
        updateFrameSize();
        var frameRect = el.frame.getBoundingClientRect();
        var sourceRect = getTriggerRect();

        if (!reduceMotion && sourceRect && frameRect.width > 0) {
            var toX = sourceRect.left + sourceRect.width / 2 - (frameRect.left + frameRect.width / 2);
            var toY = sourceRect.top + sourceRect.height / 2 - (frameRect.top + frameRect.height / 2);
            var scaleX = sourceRect.width / Math.max(1, frameRect.width);
            var scaleY = sourceRect.height / Math.max(1, frameRect.height);
            el.frame.style.transition = 'none';
            el.frame.style.transform = 'translate3d(' + toX + 'px,' + toY + 'px,0) scale(' + scaleX + ',' + scaleY + ')';
            el.frame.style.opacity = '0.6';
            // 强制一次布局，确保起点被应用，再过渡到最终位置
            void el.frame.offsetWidth;
            el.frame.style.transition = 'transform 480ms cubic-bezier(.22,1,.36,1), opacity 260ms ease';
            el.frame.style.transform = 'translate3d(0,0,0) scale(1)';
            el.frame.style.opacity = '1';
            window.setTimeout(function () {
                if (isOpen) {
                    el.frame.style.transition = '';
                }
            }, 500);
        } else if (!reduceMotion) {
            if (el.frame.animate) {
                el.frame.animate(
                    [
                        { opacity: 0, transform: 'scale(.94)' },
                        { opacity: 1, transform: 'scale(1)' }
                    ],
                    { duration: 320, easing: 'cubic-bezier(.22,1,.36,1)' }
                );
            }
        }
    }

    /* ---------------------------------------------------------------------
     * 渲染当前图片
     * ------------------------------------------------------------------- */

    function renderCurrent() {
        var item = images[currentIndex];
        if (!item) {
            return;
        }

        var token = ++loadToken;
        window.clearTimeout(spinnerTimer);
        hideSpinner();
        hideError();
        hideToast();
        cancelMediaAnimation();
        clearGhost();

        showingOriginal = false;
        originalUrl = '';
        toggleBusy = false;
        el.originalBtn.classList.remove('is-active', 'is-busy');
        el.originalBtn.setAttribute('aria-pressed', 'false');
        el.originalBtn.setAttribute('aria-label', '查看原图');
        el.originalBtn.title = '查看原图';

        resetZoom(false);

        el.baseImg.alt = item.alt || ('图片 ' + (currentIndex + 1));
        el.baseImg.src = item.src;
        el.hiImg.classList.remove('is-visible');
        el.hiImg.removeAttribute('src');

        naturalW = item.naturalWidth || 0;
        naturalH = item.naturalHeight || 0;
        if (naturalW > 0 && naturalH > 0) {
            updateFrameSize();
        } else {
            baseW = 0;
            baseH = 0;
        }

        updateMeta();
        updateOriginalButton(item);
        loadHighRes(highResSources(item.src), token);
        updateFilmstripActive();
        scheduleNeighborPreload();
    }

    function onBaseImageLoad() {
        if (!isOpen) {
            return;
        }
        if (!naturalW || !naturalH) {
            naturalW = el.baseImg.naturalWidth;
            naturalH = el.baseImg.naturalHeight;
            updateFrameSize();
            updateMeta();
        }
    }

    function onImageError() {
        if (!isOpen) {
            return;
        }
        showError();
    }

    function loadHighRes(urls, token) {
        var list = (urls || []).filter(Boolean);
        if (!list.length) {
            return;
        }

        spinnerTimer = window.setTimeout(function () {
            if (token === loadToken) {
                showSpinner();
            }
        }, 380);

        (function tryNext(position) {
            if (position >= list.length) {
                if (token === loadToken) {
                    window.clearTimeout(spinnerTimer);
                    hideSpinner();
                }
                return;
            }
            preload(list[position]).then(function (image) {
                if (token !== loadToken || !isOpen) {
                    return;
                }
                window.clearTimeout(spinnerTimer);
                showImage(image, list[position]);
                hideSpinner();
                hideError();
                scheduleNeighborPreload();
            }).catch(function () {
                tryNext(position + 1);
            });
        })(0);
    }

    function showImage(image, url) {
        el.hiImg.src = url;
        el.hiImg.alt = el.baseImg.alt;
        el.hiImg.classList.add('is-visible');
        if (image && image.naturalWidth) {
            naturalW = image.naturalWidth;
            naturalH = image.naturalHeight;
        }
        updateFrameSize();
        updateMeta();
        updateOriginalButton(images[currentIndex]);
    }

    function preload(url) {
        return new Promise(function (resolve, reject) {
            if (!url) {
                reject(new Error('empty url'));
                return;
            }
            var image = new Image();
            image.onload = function () {
                if (typeof image.decode === 'function') {
                    image.decode().then(function () { resolve(image); }).catch(function () { resolve(image); });
                } else {
                    resolve(image);
                }
            };
            image.onerror = function () {
                reject(new Error('image load failed'));
            };
            image.src = url;
        });
    }

    /* ---------------------------------------------------------------------
     * 图片地址推导
     * ------------------------------------------------------------------- */

    function optimizedMatch(src) {
        if (!src) {
            return null;
        }
        return src.match(/^(.*?\/static\/uploads\/optimized\/)([a-f0-9]+)_(?:thumbnail|medium|large|feed)\.webp(\?.*)?$/i);
    }

    function highResSources(src) {
        if (!src) {
            return [];
        }
        var match = optimizedMatch(src);
        if (!match) {
            return [src];
        }
        var prefix = match[1];
        var hash = match[2];
        var query = match[3] || '';
        var feed = prefix + hash + '_feed.webp' + query;
        var large = prefix + hash + '_large.webp' + query;
        if (feed === src) {
            return [feed];
        }
        return [feed, large];
    }

    function thumbnailUrl(src) {
        if (!src) {
            return '';
        }
        var match = optimizedMatch(src);
        if (!match) {
            return src;
        }
        return match[1] + match[2] + '_thumbnail.webp' + (match[3] || '');
    }

    function originalHash(src) {
        var match = optimizedMatch(src);
        return match ? match[2] : null;
    }

    function updateOriginalButton(item) {
        var hasOriginal = Boolean(originalHash(item && item.src));
        el.originalBtn.classList.toggle('is-unavailable', !hasOriginal);
        el.originalBtn.disabled = !hasOriginal;
    }

    /* ---------------------------------------------------------------------
     * 单图 / 多图信息
     * ------------------------------------------------------------------- */

    function updateMeta() {
        if (images.length > 1) {
            el.counter.textContent = (currentIndex + 1) + ' / ' + images.length;
        } else {
            el.counter.textContent = '';
        }
        el.resolution.textContent = naturalW && naturalH ? (naturalW + ' × ' + naturalH) : '';

        var alt = (images[currentIndex] && images[currentIndex].alt) || '';
        el.caption.textContent = alt;
        el.caption.hidden = !alt;
        overlay.classList.toggle('is-single', images.length <= 1);
    }

    function buildFilmstrip() {
        if (images.length <= 1) {
            el.filmstrip.hidden = true;
            el.filmstrip.textContent = '';
            return;
        }
        el.filmstrip.hidden = false;

        var fragment = document.createDocumentFragment();
        images.forEach(function (item, index) {
            var button = document.createElement('button');
            button.type = 'button';
            button.className = 'lightbox-thumb';
            button.dataset.index = String(index);
            button.setAttribute('aria-label', '第 ' + (index + 1) + ' 张图片');
            button.setAttribute('aria-current', 'false');
            var thumb = document.createElement('img');
            thumb.src = thumbnailUrl(item.src);
            thumb.alt = '';
            thumb.loading = 'lazy';
            thumb.decoding = 'async';
            thumb.draggable = false;
            button.appendChild(thumb);
            fragment.appendChild(button);
        });
        el.filmstrip.textContent = '';
        el.filmstrip.appendChild(fragment);
        updateFilmstripActive();
    }

    function updateFilmstripActive() {
        if (!el.filmstrip || el.filmstrip.hidden) {
            return;
        }
        var buttons = el.filmstrip.querySelectorAll('.lightbox-thumb');
        buttons.forEach(function (button, index) {
            var active = index === currentIndex;
            button.classList.toggle('is-active', active);
            button.setAttribute('aria-current', active ? 'true' : 'false');
            if (active) {
                var left = button.offsetLeft - (el.filmstrip.clientWidth - button.offsetWidth) / 2;
                el.filmstrip.scrollTo({ left: Math.max(0, left), behavior: reduceMotion ? 'auto' : 'smooth' });
            }
        });
    }

    /* ---------------------------------------------------------------------
     * 切换
     * ------------------------------------------------------------------- */

    function navigate(direction) {
        if (images.length <= 1) {
            return;
        }
        var next = (currentIndex + direction + images.length) % images.length;
        navigateTo(next, direction);
    }

    function navigateTo(index, direction) {
        if (index === currentIndex || !images[index]) {
            return;
        }
        var dir = direction || (index > currentIndex ? 1 : -1);
        var wasZoomed = zoom > 1.02;

        resetZoom(false);
        if (!wasZoomed && !reduceMotion) {
            addGhost();
        }
        currentIndex = index;
        renderCurrent();
        if (!reduceMotion) {
            animateSlide(dir);
        }
        hideHint();
    }

    function animateSlide(direction) {
        if (!el.media || !el.media.animate) {
            clearGhost();
            return;
        }
        var distance = Math.min(64, Math.max(28, window.innerWidth * 0.07)) * direction;
        mediaAnim = el.media.animate(
            [
                { transform: 'translate3d(' + distance + 'px,0,0)', opacity: 0.35 },
                { transform: 'translate3d(0,0,0)', opacity: 1 }
            ],
            { duration: 300, easing: 'cubic-bezier(.22,1,.36,1)' }
        );
        mediaAnim.onfinish = function () { mediaAnim = null; };
        mediaAnim.oncancel = function () { mediaAnim = null; };

        if (ghost && ghost.animate) {
            var animation = ghost.animate(
                [
                    { transform: 'translate3d(0,0,0)', opacity: 1 },
                    { transform: 'translate3d(' + (-distance) + 'px,0,0)', opacity: 0 }
                ],
                { duration: 240, easing: 'cubic-bezier(.4,0,.2,1)' }
            );
            animation.onfinish = clearGhost;
            animation.oncancel = clearGhost;
        } else {
            clearGhost();
        }
    }

    function cancelMediaAnimation() {
        if (mediaAnim) {
            try {
                mediaAnim.cancel();
            } catch (error) {
                // 忽略
            }
            mediaAnim = null;
        }
        el.media.style.transition = '';
        el.media.style.transform = '';
    }

    function addGhost() {
        clearGhost();
        var src = el.hiImg.classList.contains('is-visible') ? el.hiImg.src : el.baseImg.src;
        if (!src) {
            return;
        }
        ghost = document.createElement('img');
        ghost.className = 'lightbox-img lightbox-ghost';
        ghost.src = src;
        ghost.alt = '';
        ghost.draggable = false;
        el.media.appendChild(ghost);
    }

    function clearGhost() {
        if (ghost) {
            ghost.remove();
            ghost = null;
        }
    }

    /* ---------------------------------------------------------------------
     * 尺寸与缩放
     * ------------------------------------------------------------------- */

    function updateFrameSize() {
        if (!naturalW || !naturalH) {
            return;
        }

        var viewportW = window.innerWidth;
        var viewportH = window.innerHeight;
        var compact = viewportW <= 720 || viewportH <= 520;
        var sidePad = compact ? 10 : Math.min(84, viewportW * 0.07);
        var topPad = compact ? 64 : 92;
        var hasStrip = images.length > 1;
        var bottomPad = compact ? (hasStrip ? 82 : 44) : (hasStrip ? 142 : 72);

        var availableW = Math.max(80, viewportW - sidePad * 2);
        var availableH = Math.max(80, viewportH - topPad - bottomPad);
        // 允许最多 2 倍放大：先用页面已缓存的缩略图铺满画布，高清图加载后不会“跳大”
        var scale = Math.min(availableW / naturalW, availableH / naturalH, 2);

        baseW = Math.max(1, Math.round(naturalW * scale));
        baseH = Math.max(1, Math.round(naturalH * scale));
        el.frame.style.width = baseW + 'px';
        el.frame.style.height = baseH + 'px';

        maxZoom = clamp(Math.max(2, naturalW / baseW), 1, 6);
        if (zoom > maxZoom) {
            zoom = maxZoom;
        }
        clampPan();
        if (zoom > 1 || panX || panY) {
            applyTransform(false);
        } else {
            el.zoomValue.textContent = '100%';
        }
    }

    function clampPan() {
        var limitX = Math.max(0, baseW * (zoom - 1) / 2);
        var limitY = Math.max(0, baseH * (zoom - 1) / 2);
        panX = clamp(panX, -limitX, limitX);
        panY = clamp(panY, -limitY, limitY);
    }

    function applyTransform(animate) {
        window.clearTimeout(transformTimer);
        if (animate && !reduceMotion) {
            el.frame.style.transition = 'transform 300ms cubic-bezier(.22,1,.36,1)';
            transformTimer = window.setTimeout(function () {
                el.frame.style.transition = '';
            }, 320);
        } else {
            el.frame.style.transition = '';
        }
        el.frame.style.transform = 'translate3d(' + panX + 'px,' + panY + 'px,0) scale(' + zoom + ')';
        overlay.classList.toggle('is-zoomed', zoom > 1.02);
        el.zoomValue.textContent = Math.round(zoom * 100) + '%';
    }

    function zoomTo(nextZoom, anchor, animate) {
        var target = clamp(nextZoom, 1, maxZoom);
        if (Math.abs(target - zoom) < 0.001) {
            if (target <= 1.001) {
                panX = 0;
                panY = 0;
                applyTransform(animate);
            }
            return;
        }

        if (anchor && zoom > 0) {
            // 让光标/双指下方的像素在缩放后仍然停留在原处
            var stageRect = el.stage.getBoundingClientRect();
            var centerX = stageRect.left + stageRect.width / 2 + panX;
            var centerY = stageRect.top + stageRect.height / 2 + panY;
            var anchorX = anchor.x - centerX;
            var anchorY = anchor.y - centerY;
            var ratio = target / zoom;
            panX += anchorX * (1 - ratio);
            panY += anchorY * (1 - ratio);
        }

        zoom = target;
        if (zoom <= 1.001) {
            zoom = 1;
            panX = 0;
            panY = 0;
        }
        clampPan();
        applyTransform(animate);
        hideHint();
    }

    function resetZoom(animate) {
        zoom = 1;
        panX = 0;
        panY = 0;
        applyTransform(animate);
    }

    function toggleZoomAt(x, y) {
        if (zoom > 1.05) {
            resetZoom(true);
        } else {
            zoomTo(Math.min(2.5, maxZoom), { x: x, y: y }, true);
        }
    }

    /* ---------------------------------------------------------------------
     * 手势
     * ------------------------------------------------------------------- */

    function onWheel(event) {
        if (!isOpen) {
            return;
        }
        event.preventDefault();
        var delta = event.deltaY;
        if (event.deltaMode === 1) {
            delta *= 16;
        } else if (event.deltaMode === 2) {
            delta *= window.innerHeight;
        }
        var factor = Math.exp(-delta * 0.0015);
        factor = clamp(factor, 0.7, 1.4);
        zoomTo(zoom * factor, { x: event.clientX, y: event.clientY }, false);
    }

    function onPointerDown(event) {
        if (!isOpen || event.button > 0) {
            return;
        }
        if (event.target.closest('.lightbox-chrome')) {
            return;
        }
        touchLike = event.pointerType !== 'mouse';

        if (pointers.length === 0) {
            gesture = {
                type: event.pointerType,
                startX: event.clientX,
                startY: event.clientY,
                lastX: event.clientX,
                lastY: event.clientY,
                startTime: Date.now(),
                startPanX: panX,
                startPanY: panY,
                moved: false,
                mode: zoom > 1.02 ? 'pan' : (touchLike ? 'swipe' : 'idle')
            };
            if (gesture.mode === 'pan') {
                el.frame.classList.add('is-panning');
            }
        }

        pointers.push({ id: event.pointerId, x: event.clientX, y: event.clientY });
        if (pointers.length === 2) {
            gesture = null;
            el.media.style.transition = '';
            el.media.style.transform = '';
            pinch = {
                lastDist: pointerDistance(),
                lastMid: pointerMidpoint()
            };
        }

        hideHint();
        // 只拦截触摸/手写笔的原生手势；鼠标保留 click / dblclick 语义
        if (event.pointerType !== 'mouse' && event.target.closest('.lightbox-frame')) {
            event.preventDefault();
        }
    }

    function onPointerMove(event) {
        if (!isOpen) {
            return;
        }
        var tracked = false;
        for (var i = 0; i < pointers.length; i += 1) {
            if (pointers[i].id === event.pointerId) {
                pointers[i].x = event.clientX;
                pointers[i].y = event.clientY;
                tracked = true;
                break;
            }
        }
        if (!tracked) {
            return;
        }

        if (pointers.length >= 2 && pinch) {
            var distance = pointerDistance();
            var midpoint = pointerMidpoint();
            var ratio = pinch.lastDist > 0 ? distance / pinch.lastDist : 1;
            if (Math.abs(ratio - 1) > 0.001) {
                zoomTo(zoom * ratio, midpoint, false);
            }
            panX += midpoint.x - pinch.lastMid.x;
            panY += midpoint.y - pinch.lastMid.y;
            // 两指拖动时允许短暂越界，松手后再回弹，手感更顺
            var limitX = Math.max(0, baseW * (zoom - 1) / 2);
            var limitY = Math.max(0, baseH * (zoom - 1) / 2);
            panX = clamp(panX, -limitX, limitX);
            panY = clamp(panY, -limitY, limitY);
            applyTransform(false);
            pinch.lastDist = distance;
            pinch.lastMid = midpoint;
            return;
        }

        if (!gesture) {
            return;
        }

        var deltaX = event.clientX - gesture.startX;
        var deltaY = event.clientY - gesture.startY;
        if (Math.abs(deltaX) > 4 || Math.abs(deltaY) > 4) {
            gesture.moved = true;
            lastTap.time = 0;
        }
        gesture.lastX = event.clientX;
        gesture.lastY = event.clientY;

        if (gesture.mode === 'pan') {
            panX = gesture.startPanX + deltaX;
            panY = gesture.startPanY + deltaY;
            clampPan();
            applyTransform(false);
        } else if (gesture.mode === 'swipe') {
            var resistance = Math.abs(deltaX) > 140 ? 0.18 : 0.36;
            el.media.style.transition = '';
            el.media.style.transform = 'translate3d(' + (deltaX * resistance) + 'px,0,0)';
        }
    }

    function onPointerUp(event) {
        if (!isOpen) {
            return;
        }
        var wasTracked = false;
        for (var i = 0; i < pointers.length; i += 1) {
            if (pointers[i].id === event.pointerId) {
                pointers.splice(i, 1);
                wasTracked = true;
                break;
            }
        }
        if (!wasTracked) {
            return;
        }

        if (pinch) {
            if (pointers.length < 2) {
                pinch = null;
                if (zoom <= 1.01) {
                    resetZoom(true);
                }
            }
            return;
        }

        if (!gesture) {
            return;
        }

        var current = gesture;
        gesture = null;
        el.frame.classList.remove('is-panning');

        if (current.mode === 'swipe') {
            var deltaX = event.clientX - current.startX;
            var elapsed = Math.max(1, Date.now() - current.startTime);
            var velocity = deltaX / elapsed;
            var threshold = Math.min(120, window.innerWidth * 0.16);

            if (current.moved && (Math.abs(deltaX) > threshold || Math.abs(velocity) > 0.55)) {
                el.media.style.transition = '';
                el.media.style.transform = '';
                navigate(deltaX < 0 ? 1 : -1);
                return;
            }

            el.media.style.transition = reduceMotion ? '' : 'transform 200ms cubic-bezier(.22,1,.36,1)';
            el.media.style.transform = '';
            window.setTimeout(function () {
                el.media.style.transition = '';
            }, 220);
        }

        if (!current.moved && current.type !== 'mouse') {
            handleTouchTap(event.clientX, event.clientY, event.target);
        }
    }

    function pointerDistance() {
        if (pointers.length < 2) {
            return 0;
        }
        var first = pointers[0];
        var second = pointers[1];
        return Math.hypot(first.x - second.x, first.y - second.y);
    }

    function pointerMidpoint() {
        if (pointers.length < 2) {
            return { x: 0, y: 0 };
        }
        return {
            x: (pointers[0].x + pointers[1].x) / 2,
            y: (pointers[0].y + pointers[1].y) / 2
        };
    }

    function handleTouchTap(x, y, target) {
        if (!isOpen) {
            return;
        }
        if (target && target.closest('.lightbox-chrome')) {
            return;
        }
        var now = Date.now();
        lastTouchAt = now;
        if (now - lastTap.time < 300 && Math.hypot(x - lastTap.x, y - lastTap.y) < 40) {
            lastTap.time = 0;
            toggleZoomAt(x, y);
            return;
        }
        lastTap = { time: now, x: x, y: y };
        window.setTimeout(function () {
            if (lastTap.time === now && isOpen) {
                handleTapAction(x, y, target);
            }
        }, 300);
    }

    // 单击：图片左右两侧翻页，中间区域切换控件显隐
    function handleTapAction(x, y, target) {
        if (!target || !target.closest('.lightbox-frame')) {
            return;
        }
        var rect = el.frame.getBoundingClientRect();
        var inside = rect.width > 0 && y >= rect.top && y <= rect.bottom &&
            x >= rect.left && x <= rect.right;
        if (inside && images.length > 1 && zoom <= 1.02) {
            var ratio = (x - rect.left) / rect.width;
            if (ratio <= 0.28) {
                navigate(-1);
                return;
            }
            if (ratio >= 0.72) {
                navigate(1);
                return;
            }
        }
        overlay.classList.toggle('chrome-hidden');
    }

    function resetPointers() {
        pointers = [];
        pinch = null;
        gesture = null;
        if (el.frame) {
            el.frame.classList.remove('is-panning');
        }
        if (el.media) {
            el.media.style.transition = '';
            el.media.style.transform = '';
        }
    }

    /* ---------------------------------------------------------------------
     * 原图 / 下载 / 全屏
     * ------------------------------------------------------------------- */

    function toggleOriginal() {
        if (toggleBusy) {
            return;
        }
        var item = images[currentIndex];
        if (!item) {
            return;
        }
        var hash = originalHash(item.src);
        if (!hash) {
            toast('当前图片没有可用的原图', 'error');
            return;
        }

        if (showingOriginal) {
            showingOriginal = false;
            originalUrl = '';
            el.originalBtn.classList.remove('is-active');
            el.originalBtn.setAttribute('aria-pressed', 'false');
            el.originalBtn.setAttribute('aria-label', '查看原图');
            el.originalBtn.title = '查看原图';
            loadHighRes(highResSources(item.src), ++loadToken);
            toast('已切换回优化图');
            return;
        }

        toggleBusy = true;
        el.originalBtn.classList.add('is-busy');
        var token = loadToken;
        showSpinner();

        fetchOriginalUrl(hash).then(function (payload) {
            if (!isOpen || token !== loadToken || item !== images[currentIndex]) {
                return null;
            }
            if (!payload || !payload.exists || !payload.original_url) {
                throw new Error('原图不存在');
            }
            return preload(payload.original_url).then(function (image) {
                return { image: image, url: payload.original_url };
            });
        }).then(function (result) {
            if (!result || !isOpen || token !== loadToken || item !== images[currentIndex]) {
                return;
            }
            originalUrl = result.url;
            showingOriginal = true;
            showImage(result.image, result.url);
            el.originalBtn.classList.add('is-active');
            el.originalBtn.setAttribute('aria-pressed', 'true');
            el.originalBtn.setAttribute('aria-label', '返回优化图');
            el.originalBtn.title = '返回优化图';
            toast('已切换到原图');
        }).catch(function () {
            if (isOpen && token === loadToken) {
                toast('原图加载失败，可能文件已被清理', 'error');
            }
        }).finally(function () {
            toggleBusy = false;
            el.originalBtn.classList.remove('is-busy');
            hideSpinner();
        });
    }

    function fetchOriginalUrl(hash) {
        var url = '/api/image/original-url?hash=' + encodeURIComponent(hash);
        if (window.AppHttp && typeof window.AppHttp.json === 'function') {
            return window.AppHttp.json(url, { silent: true });
        }
        return fetch(url, { headers: { Accept: 'application/json' } }).then(function (response) {
            if (!response.ok) {
                throw new Error('HTTP ' + response.status);
            }
            return response.json();
        });
    }

    function downloadCurrent() {
        var item = images[currentIndex];
        if (!item) {
            return;
        }
        var src = (showingOriginal && originalUrl)
            ? originalUrl
            : (el.hiImg.classList.contains('is-visible') && el.hiImg.src ? el.hiImg.src : (el.baseImg.src || item.src));
        if (!src) {
            return;
        }

        var filename = buildFilename(src, item);
        el.downloadBtn.classList.add('is-busy');

        var request;
        if (window.AppHttp && typeof window.AppHttp.request === 'function') {
            request = window.AppHttp.request(src, { silent: true }).then(function (response) {
                return response.blob();
            });
        } else {
            request = fetch(src).then(function (response) {
                if (!response.ok) {
                    throw new Error('HTTP ' + response.status);
                }
                return response.blob();
            });
        }

        request.then(function (blob) {
            saveBlob(blob, filename);
            toast('图片已保存');
        }).catch(function () {
            var link = document.createElement('a');
            link.href = src;
            link.download = filename;
            link.target = '_blank';
            link.rel = 'noopener';
            document.body.appendChild(link);
            link.click();
            link.remove();
            toast('已打开图片，可长按或右键保存');
        }).finally(function () {
            el.downloadBtn.classList.remove('is-busy');
        });
    }

    function buildFilename(src, item) {
        var name = (item && item.alt || '').trim().replace(/[\\/:*?"<>|\n\r]+/g, '-').slice(0, 60);
        var match = String(src).match(/\.([a-z0-9]{2,5})(?:\?|#|$)/i);
        var extension = match ? match[1].toLowerCase() : 'webp';
        if (extension === 'jpeg') {
            extension = 'jpg';
        }
        return (name || ('image-' + (currentIndex + 1))) + '.' + extension;
    }

    function saveBlob(blob, filename) {
        var url = URL.createObjectURL(blob);
        var link = document.createElement('a');
        link.href = url;
        link.download = filename;
        document.body.appendChild(link);
        link.click();
        link.remove();
        window.setTimeout(function () {
            URL.revokeObjectURL(url);
        }, 1000);
    }

    function toggleFullscreen() {
        if (!document.fullscreenElement) {
            var request = overlay.requestFullscreen({ navigationUI: 'hide' });
            if (request && typeof request.catch === 'function') {
                request.catch(function () {
                    toast('当前浏览器不支持全屏', 'error');
                });
            }
        } else if (document.exitFullscreen) {
            document.exitFullscreen();
        }
    }

    function onFullscreenChange() {
        if (!isOpen) {
            return;
        }
        var active = Boolean(document.fullscreenElement);
        el.fullscreenBtn.setAttribute('aria-label', active ? '退出全屏' : '全屏查看');
        el.fullscreenBtn.title = active ? '退出全屏' : '全屏查看';
        window.setTimeout(onViewportChange, 80);
    }

    /* ---------------------------------------------------------------------
     * 状态与提示
     * ------------------------------------------------------------------- */

    function showSpinner() {
        el.spinner.classList.add('is-visible');
    }

    function hideSpinner() {
        el.spinner.classList.remove('is-visible');
    }

    function showError() {
        el.error.hidden = false;
    }

    function hideError() {
        el.error.hidden = true;
    }

    function showHintOnce() {
        var storageKey = 'lightbox-hint-seen';
        try {
            if (window.localStorage.getItem(storageKey) === '1') {
                return;
            }
        } catch (error) {
            // 隐私模式下 localStorage 可能不可用
        }
        el.hint.textContent = touchLike || window.matchMedia('(hover: none)').matches
            ? '双指缩放 · 点两侧或滑动切换 · 点按隐藏'
            : '双击放大 · 滚轮缩放 · ← → 切换 · Esc 关闭';
        el.hint.classList.add('is-visible');
        window.clearTimeout(hintTimer);
        hintTimer = window.setTimeout(hideHint, 4200);
        try {
            window.localStorage.setItem(storageKey, '1');
        } catch (error) {
            // 忽略
        }
    }

    function hideHint() {
        window.clearTimeout(hintTimer);
        if (el.hint) {
            el.hint.classList.remove('is-visible');
        }
    }

    function scheduleNeighborPreload() {
        window.setTimeout(function () {
            if (!isOpen || images.length <= 1) {
                return;
            }
            [1, -1].forEach(function (offset) {
                var item = images[(currentIndex + offset + images.length) % images.length];
                if (!item) {
                    return;
                }
                var urls = highResSources(item.src);
                if (urls[0]) {
                    preload(urls[0]).catch(function () {
                        // 相邻图片预加载失败无需打扰用户
                    });
                }
            });
        }, 260);
    }

    function focusElement(element) {
        if (!element) {
            return;
        }
        try {
            element.focus({ preventScroll: true });
        } catch (error) {
            element.focus();
        }
    }

    function onViewportChange() {
        if (!isOpen) {
            return;
        }
        updateFrameSize();
        applyTransform(false);
    }

    function onKeyDown(event) {
        if (!isOpen) {
            return;
        }
        if (event.metaKey || event.ctrlKey || event.altKey) {
            return;
        }

        var key = event.key;
        if (event.target && /^(input|textarea|select)$/i.test(event.target.tagName || '')) {
            return;
        }

        var handled = true;
        switch (key) {
            case 'Escape':
                closeLightbox();
                break;
            case 'ArrowLeft':
                navigate(-1);
                break;
            case 'ArrowRight':
                navigate(1);
                break;
            case '+':
            case '=':
                zoomTo(zoom * 1.6, null, true);
                break;
            case '-':
            case '_':
                zoomTo(zoom / 1.6, null, true);
                break;
            case '0':
                resetZoom(true);
                break;
            case 'f':
            case 'F':
                if (!el.fullscreenBtn.hidden) {
                    toggleFullscreen();
                }
                break;
            case 'Tab':
                trapFocus(event);
                break;
            default:
                handled = false;
                // 吞掉其余单键快捷键（例如页面上的 R 键），避免在预览时误触
                if (key.length === 1) {
                    event.stopPropagation();
                }
                break;
        }

        if (handled) {
            event.preventDefault();
            event.stopPropagation();
        }
    }

    function trapFocus(event) {
        var focusable = Array.prototype.filter.call(
            overlay.querySelectorAll('button:not([disabled]):not([hidden])'),
            function (node) {
                return node.offsetParent !== null;
            }
        );
        if (!focusable.length) {
            return;
        }
        var first = focusable[0];
        var last = focusable[focusable.length - 1];
        if (!overlay.contains(document.activeElement)) {
            event.preventDefault();
            first.focus();
            return;
        }
        if (document.activeElement === overlay) {
            event.preventDefault();
            (event.shiftKey ? last : first).focus();
            return;
        }
        if (event.shiftKey && document.activeElement === first) {
            event.preventDefault();
            last.focus();
        } else if (!event.shiftKey && document.activeElement === last) {
            event.preventDefault();
            first.focus();
        }
    }

    /* ---------------------------------------------------------------------
     * 初始化
     * ------------------------------------------------------------------- */

    function initialize() {
        createLightbox();
        collectImages();
        addImageClickHandlers();
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', initialize);
    } else {
        initialize();
    }
})();
