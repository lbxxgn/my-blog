// base.html 全局脚本（由模板内联 JS 外置而来）
// 包含：导航下拉菜单、主题切换、全局工具函数（getCsrfToken/showAppToast/showAppConfirm/showAppPrompt）
    // Dropdown Menu Click Handler
    document.addEventListener('DOMContentLoaded', function() {
        // Prevent dropdowns from closing when moving mouse inside
        document.querySelectorAll('.dropdown').forEach(dropdown => {
            dropdown.addEventListener('mouseleave', function(e) {
                // Don't close on mouseleave, only on outside click
                e.stopPropagation();
            });

            dropdown.addEventListener('mouseenter', function(e) {
                e.stopPropagation();
            });
        });

        // Handle all dropdown toggles
        const dropdownToggles = document.querySelectorAll('.dropdown-toggle');

        dropdownToggles.forEach(toggle => {
            toggle.addEventListener('click', function(e) {
                e.preventDefault();
                e.stopPropagation();

                const dropdown = this.closest('.dropdown');
                const menu = dropdown.querySelector('.dropdown-menu');

                // Close all other dropdowns
                document.querySelectorAll('.dropdown').forEach(d => {
                    if (d !== dropdown) {
                        const m = d.querySelector('.dropdown-menu');
                        const t = d.querySelector('.dropdown-toggle');
                        if (m) m.classList.remove('show');
                        if (t) t.setAttribute('aria-expanded', 'false');
                    }
                });

                // Toggle current dropdown
                const opened = menu.classList.toggle('show');
                toggle.setAttribute('aria-expanded', opened ? 'true' : 'false');
            });

            toggle.addEventListener('keydown', function(e) {
                if (e.key === 'Escape') {
                    const menu = this.closest('.dropdown')?.querySelector('.dropdown-menu');
                    if (menu) menu.classList.remove('show');
                    this.setAttribute('aria-expanded', 'false');
                    this.focus();
                }
            });
        });

        document.addEventListener('keydown', function(e) {
            if (e.key !== 'Escape') return;
            document.querySelectorAll('.dropdown-menu.show').forEach(menu => menu.classList.remove('show'));
            document.querySelectorAll('.dropdown-toggle').forEach(toggle => toggle.setAttribute('aria-expanded', 'false'));
        });

        // Close dropdowns when clicking outside (not on navigation)
        document.addEventListener('click', function(e) {
            const nav = document.querySelector('nav');
            if (nav && !nav.contains(e.target)) {
                document.querySelectorAll('.dropdown-menu').forEach(menu => {
                    menu.classList.remove('show');
                });
            }
        });

        // Keep dropdown open when hovering over menu items
        document.querySelectorAll('.dropdown-menu').forEach(menu => {
            menu.addEventListener('mouseenter', function(e) {
                e.stopPropagation();
            });

            menu.addEventListener('mouseleave', function(e) {
                e.stopPropagation();
            });
        });

        // Nav theme toggle (desktop)
        const themeToggleNav = document.getElementById('themeToggleNav');
        const mobileThemeToggle = document.getElementById('mobileThemeToggle');

        function applyTheme(newTheme) {
            if (newTheme === 'dark') {
                document.body.classList.add('dark-theme');
            } else {
                document.body.classList.remove('dark-theme');
            }
            localStorage.setItem('theme', newTheme);
            // 同步 iOS 状态栏 / 工具栏颜色，避免暗色主题配浅色状态栏
            if (typeof window.syncThemeColor === 'function') {
                window.syncThemeColor(newTheme === 'dark');
            }
            // 图标由 CSS 根据 body.dark-theme 切换，这里不再写 emoji
            const icon = newTheme === 'dark' ? '日间' : '夜间';
            const mobileIcon = document.getElementById('mobileThemeIcon');
            const mobileText = document.getElementById('mobileThemeText');
            if (mobileText) mobileText.textContent = newTheme === 'dark' ? '亮色模式' : '暗色模式';
            // Sync dropdown toggle if visible
            const innerIcon = document.querySelector('.theme-toggle-icon');
            const innerText = document.querySelector('.theme-toggle-text');
            if (innerIcon) innerIcon.textContent = icon;
            if (innerText) innerText.textContent = newTheme === 'dark' ? '亮色' : '暗色';
        }

        function toggleTheme() {
            const isDark = document.body.classList.contains('dark-theme');
            applyTheme(isDark ? 'light' : 'dark');
        }

        if (themeToggleNav) {
            themeToggleNav.addEventListener('click', toggleTheme);
        }
        if (mobileThemeToggle) {
            mobileThemeToggle.addEventListener('click', toggleTheme);
        }
        // Set initial icon from the actual applied theme (inline script may follow system preference)
        const isDarkNow = document.body.classList.contains('dark-theme');
        const mobileThemeIcon = document.getElementById('mobileThemeIcon');
        const mobileThemeText = document.getElementById('mobileThemeText');
        if (mobileThemeText) mobileThemeText.textContent = isDarkNow ? '亮色模式' : '暗色模式';
    });


window.getCsrfToken = function() {
    return document.querySelector('meta[name="csrf_token"]')?.content || '';
};
window.showAppToast = function(message, type = 'success') {
    const toast = document.createElement('div');
    toast.textContent = message;
    // iOS 27 / Safari 27 起支持 ariaNotify：优先用它做屏幕阅读器播报，
    // 避免 aria-live 与新 API 重复朗读；旧浏览器继续用 aria-live。
    if (typeof document.body.ariaNotify === 'function') {
        try {
            document.body.ariaNotify(message);
        } catch (error) {
            // 忽略播报失败，视觉提示不受影响
        }
    } else {
        toast.setAttribute('role', 'status');
        toast.setAttribute('aria-live', 'polite');
    }
    toast.style.position = 'fixed';
    toast.style.left = '50%';
    toast.style.bottom = '32px';
    toast.style.transform = 'translateX(-50%) translateY(14px)';
    toast.style.padding = '12px 18px';
    toast.style.borderRadius = '999px';
    toast.style.fontSize = '14px';
    toast.style.fontWeight = '600';
    toast.style.color = '#fff';
    toast.style.background = type === 'error'
        ? 'linear-gradient(135deg, rgba(232, 93, 117, 0.96), rgba(201, 61, 86, 0.96))'
        : 'linear-gradient(135deg, rgba(26, 188, 156, 0.96), rgba(22, 160, 137, 0.96))';
    toast.style.boxShadow = type === 'error'
        ? '0 8px 24px rgba(201, 61, 86, 0.28)'
        : '0 8px 24px rgba(22, 160, 137, 0.24)';
    toast.style.opacity = '0';
    toast.style.transition = 'opacity 0.22s ease, transform 0.22s ease';
    toast.style.zIndex = '10000';
    document.body.appendChild(toast);

    requestAnimationFrame(() => {
        toast.style.opacity = '1';
        toast.style.transform = 'translateX(-50%) translateY(0)';
    });

    setTimeout(() => {
        toast.style.opacity = '0';
        toast.style.transform = 'translateX(-50%) translateY(10px)';
        setTimeout(() => toast.remove(), 220);
    }, 2200);
};
window.showAppConfirm = function(message, options = {}) {
    return new Promise((resolve) => {
        const overlay = document.createElement('div');
        const dialog = document.createElement('div');
        const text = document.createElement('div');
        const actions = document.createElement('div');
        const cancelBtn = document.createElement('button');
        const confirmBtn = document.createElement('button');

        overlay.style.position = 'fixed';
        overlay.style.inset = '0';
        overlay.style.background = 'rgba(15, 23, 42, 0.32)';
        overlay.style.backdropFilter = 'blur(10px)';
        overlay.style.zIndex = '10001';
        overlay.style.display = 'flex';
        overlay.style.alignItems = 'center';
        overlay.style.justifyContent = 'center';
        overlay.style.padding = '20px';
        dialog.setAttribute('role', 'alertdialog');
        dialog.setAttribute('aria-modal', 'true');

        dialog.style.width = 'min(92vw, 420px)';
        dialog.style.borderRadius = '18px';
        dialog.style.background = 'var(--card-bg, #fff)';
        dialog.style.color = 'var(--text-color, #111827)';
        dialog.style.border = '1px solid var(--border-color, rgba(15, 23, 42, 0.08))';
        dialog.style.boxShadow = '0 24px 64px rgba(15, 23, 42, 0.18)';
        dialog.style.padding = '20px';

        text.textContent = message;
        text.style.whiteSpace = 'pre-wrap';
        text.style.lineHeight = '1.6';
        text.style.fontSize = '15px';

        actions.style.display = 'flex';
        actions.style.justifyContent = 'flex-end';
        actions.style.gap = '10px';
        actions.style.marginTop = '18px';

        cancelBtn.type = 'button';
        cancelBtn.textContent = options.cancelText || '取消';
        cancelBtn.style.padding = '9px 16px';
        cancelBtn.style.borderRadius = '10px';
        cancelBtn.style.border = '1px solid var(--border-color, #d1d5db)';
        cancelBtn.style.background = 'transparent';
        cancelBtn.style.color = 'inherit';
        cancelBtn.style.cursor = 'pointer';

        confirmBtn.type = 'button';
        confirmBtn.textContent = options.confirmText || '确认';
        confirmBtn.style.padding = '9px 16px';
        confirmBtn.style.borderRadius = '10px';
        confirmBtn.style.border = 'none';
        confirmBtn.style.background = options.destructive
            ? 'linear-gradient(135deg, #ef4444, #dc2626)'
            : 'linear-gradient(135deg, #10b981, #059669)';
        confirmBtn.style.color = '#fff';
        confirmBtn.style.cursor = 'pointer';

        const cleanup = (result) => {
            document.removeEventListener('keydown', onKeyDown);
            overlay.remove();
            resolve(result);
        };
        const onKeyDown = (event) => {
            if (event.key === 'Escape') {
                event.preventDefault();
                cleanup(false);
            } else if (event.key === 'Tab') {
                const focusables = [cancelBtn, confirmBtn];
                const index = focusables.indexOf(document.activeElement);
                event.preventDefault();
                focusables[(index + (event.shiftKey ? -1 : 1) + focusables.length) % focusables.length].focus();
            }
        };

        overlay.addEventListener('click', (event) => {
            if (event.target === overlay) {
                cleanup(false);
            }
        });
        cancelBtn.addEventListener('click', () => cleanup(false));
        confirmBtn.addEventListener('click', () => cleanup(true));
        document.addEventListener('keydown', onKeyDown);

        actions.appendChild(cancelBtn);
        actions.appendChild(confirmBtn);
        dialog.appendChild(text);
        dialog.appendChild(actions);
        overlay.appendChild(dialog);
        document.body.appendChild(overlay);
        confirmBtn.focus();
    });
};
window.showAppPrompt = function(message, defaultValue = '', options = {}) {
    return new Promise((resolve) => {
        const overlay = document.createElement('div');
        const dialog = document.createElement('div');
        const text = document.createElement('div');
        const input = document.createElement('input');
        const actions = document.createElement('div');
        const cancelBtn = document.createElement('button');
        const confirmBtn = document.createElement('button');

        overlay.style.position = 'fixed';
        overlay.style.inset = '0';
        overlay.style.background = 'rgba(15, 23, 42, 0.32)';
        overlay.style.backdropFilter = 'blur(10px)';
        overlay.style.zIndex = '10001';
        overlay.style.display = 'flex';
        overlay.style.alignItems = 'center';
        overlay.style.justifyContent = 'center';
        overlay.style.padding = '20px';

        dialog.style.width = 'min(92vw, 420px)';
        dialog.style.borderRadius = '18px';
        dialog.style.background = 'var(--card-bg, #fff)';
        dialog.style.color = 'var(--text-color, #111827)';
        dialog.style.border = '1px solid var(--border-color, rgba(15, 23, 42, 0.08))';
        dialog.style.boxShadow = '0 24px 64px rgba(15, 23, 42, 0.18)';
        dialog.style.padding = '20px';

        text.textContent = message;
        text.style.whiteSpace = 'pre-wrap';
        text.style.lineHeight = '1.6';
        text.style.fontSize = '15px';

        input.type = 'text';
        input.value = defaultValue || '';
        input.placeholder = options.placeholder || '';
        input.style.width = '100%';
        input.style.marginTop = '14px';
        input.style.padding = '11px 12px';
        input.style.borderRadius = '10px';
        input.style.border = '1px solid var(--border-color, #d1d5db)';
        input.style.background = 'transparent';
        input.style.color = 'inherit';

        actions.style.display = 'flex';
        actions.style.justifyContent = 'flex-end';
        actions.style.gap = '10px';
        actions.style.marginTop = '18px';

        cancelBtn.type = 'button';
        cancelBtn.textContent = options.cancelText || '取消';
        cancelBtn.style.padding = '9px 16px';
        cancelBtn.style.borderRadius = '10px';
        cancelBtn.style.border = '1px solid var(--border-color, #d1d5db)';
        cancelBtn.style.background = 'transparent';
        cancelBtn.style.color = 'inherit';
        cancelBtn.style.cursor = 'pointer';

        confirmBtn.type = 'button';
        confirmBtn.textContent = options.confirmText || '确认';
        confirmBtn.style.padding = '9px 16px';
        confirmBtn.style.borderRadius = '10px';
        confirmBtn.style.border = 'none';
        confirmBtn.style.background = 'linear-gradient(135deg, #10b981, #059669)';
        confirmBtn.style.color = '#fff';
        confirmBtn.style.cursor = 'pointer';

        const cleanup = (result) => {
            overlay.remove();
            resolve(result);
        };

        overlay.addEventListener('click', (event) => {
            if (event.target === overlay) {
                cleanup(null);
            }
        });
        cancelBtn.addEventListener('click', () => cleanup(null));
        confirmBtn.addEventListener('click', () => cleanup(input.value));
        input.addEventListener('keydown', (event) => {
            if (event.key === 'Enter') {
                event.preventDefault();
                cleanup(input.value);
            } else if (event.key === 'Escape') {
                event.preventDefault();
                cleanup(null);
            }
        });

        actions.appendChild(cancelBtn);
        actions.appendChild(confirmBtn);
        dialog.appendChild(text);
        dialog.appendChild(input);
        dialog.appendChild(actions);
        overlay.appendChild(dialog);
        document.body.appendChild(overlay);
        input.focus();
        input.select();
    });
};

document.addEventListener('submit', async function(event) {
    const form = event.target;
    if (!(form instanceof HTMLFormElement) || !form.dataset.confirm) {
        return;
    }
    if (form.dataset.confirmed === 'true') {
        delete form.dataset.confirmed;
        return;
    }

    event.preventDefault();
    const confirmed = await window.showAppConfirm(form.dataset.confirm, {
        destructive: form.dataset.confirmDestructive === 'true',
        confirmText: form.dataset.confirmText || '确认'
    });
    if (confirmed) {
        form.dataset.confirmed = 'true';
        form.requestSubmit ? form.requestSubmit() : form.submit();
    }
}, true);

document.addEventListener('click', async function(event) {
    const trigger = event.target.closest('a[data-confirm]');
    if (!trigger) {
        return;
    }
    if (trigger.dataset.confirmed === 'true') {
        delete trigger.dataset.confirmed;
        return;
    }

    event.preventDefault();
    const confirmed = await window.showAppConfirm(trigger.dataset.confirm, {
        destructive: trigger.dataset.confirmDestructive === 'true',
        confirmText: trigger.dataset.confirmText || '确认'
    });
    if (confirmed) {
        trigger.dataset.confirmed = 'true';
        window.location.href = trigger.href;
    }
}, true);

// Flash 消息：5 秒后自动淡出移除
document.addEventListener('DOMContentLoaded', function() {
    document.querySelectorAll('main .alert').forEach(function(el) {
        el.setAttribute('role', 'alert');
        setTimeout(function() {
            el.style.transition = 'opacity 0.4s ease';
            el.style.opacity = '0';
            setTimeout(function() { el.remove(); }, 400);
        }, 5000);
    });
});

// PWA：注册最小 Service Worker（仅满足安装条件，无离线缓存）
// 原为 base.html 内联脚本，失败静默处理（浏览器不支持 / 非安全上下文都会走到 catch）
(function () {
    var isLocal = ['localhost', '127.0.0.1'].indexOf(location.hostname) !== -1;
    if (location.protocol !== 'https:' && !isLocal) return;
    if (!('serviceWorker' in navigator)) return;
    navigator.serviceWorker.register('/sw.js').catch(function () {
        // 注册失败不打扰用户
    });
})();

// 标签/分类数据：从 base.html 的 JSON 块读出，挂到 window 供 mobile-editor.js 使用
// 原为一段可执行内联脚本，改成 data 块后这里做桥接
(function () {
    var el = document.getElementById('site-lookup-data');
    if (!el) {
        window.availableTags = window.availableTags || [];
        window.availableCategories = window.availableCategories || [];
        return;
    }
    try {
        var data = JSON.parse(el.textContent) || {};
        window.availableTags = data.tags || [];
        window.availableCategories = data.categories || [];
    } catch (error) {
        window.availableTags = [];
        window.availableCategories = [];
        console.error('Failed to parse site lookup data:', error);
    }
})();

// 移动端全局返回按钮（原 base.html 里的 onclick，改为 data-action + 事件委托）
document.addEventListener('click', function (event) {
    var btn = event.target.closest('[data-action="back"], [data-action="back-home"]');
    if (!btn) return;
    var homeUrl = btn.dataset.homeUrl || '/';
    if (btn.dataset.action === 'back-home') {
        window.location.href = homeUrl;
    } else if (window.history.length > 1) {
        window.history.back();
    } else {
        window.location.href = homeUrl;
    }
});
