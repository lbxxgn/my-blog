/**
 * 首帧前应用主题，避免暗色闪烁（FOUC），并对外暴露统一的主题管理接口。
 *
 * 必须同步加载（不要加 defer），并在 <body> 开头执行：
 * 提前给 body 加上 dark-theme，后续样式才会按暗色渲染。
 *
 * 主题偏好三态：
 *   'light' 固定亮色
 *   'dark'  固定暗色
 *   'auto'  跟随系统 prefers-color-scheme，系统切换时实时生效（缺省值）
 * 数据源统一为 localStorage.theme，base.js / command-palette.js 通过
 * window.themeManager 读写，避免各自维护一套逻辑。
 */
(function () {
    'use strict';

    var STORAGE_KEY = 'theme';
    var MODES = ['light', 'dark', 'auto'];
    var LABELS = {
        light: '亮色模式',
        dark: '暗色模式',
        auto: '跟随系统'
    };
    var THEME_COLORS = {
        light: '#edf3f8',
        dark: '#0b1220'
    };

    var mediaQuery = window.matchMedia
        ? window.matchMedia('(prefers-color-scheme: dark)')
        : null;
    var currentPreference = 'auto';

    /**
     * 同步 iOS Safari 工具栏 / 窗口底色。
     * 主屏 Web App 的状态栏样式由 apple-mobile-web-app-status-bar-style 固定在
     * 安装时，无法随主题切换；浏览器内则由 theme-color 决定。
     * 站点主题可能和系统配色不一致（固定亮/暗），因此不能只靠
     * <meta media="prefers-color-scheme">，必须在切主题时手动更新。
     */
    function syncThemeColor(isDark) {
        var meta = document.querySelector('meta[name="theme-color"]');
        if (!meta) {
            meta = document.createElement('meta');
            meta.setAttribute('name', 'theme-color');
            document.head.appendChild(meta);
        }
        meta.setAttribute('content', isDark ? THEME_COLORS.dark : THEME_COLORS.light);
    }

    window.syncThemeColor = syncThemeColor;

    function normalize(preference) {
        return MODES.indexOf(preference) >= 0 ? preference : 'auto';
    }

    function systemPrefersDark() {
        return !!(mediaQuery && mediaQuery.matches);
    }

    function resolve(preference) {
        if (preference === 'auto') {
            return systemPrefersDark() ? 'dark' : 'light';
        }
        return preference === 'dark' ? 'dark' : 'light';
    }

    function readStoredPreference() {
        try {
            return normalize(localStorage.getItem(STORAGE_KEY));
        } catch (error) {
            // localStorage 不可用（隐私模式等）时跟随系统
            return 'auto';
        }
    }

    function writeStoredPreference(preference) {
        try {
            localStorage.setItem(STORAGE_KEY, preference);
        } catch (error) {
            // 存不上就只在本次会话生效，不阻断切换
        }
    }

    function nextPreference() {
        // 从「跟随系统」出发时直接切到与当前效果相反的一档，
        // 保证点一下就能看到变化；其余情况按 亮 → 暗 → 跟随系统 循环。
        if (currentPreference === 'auto') {
            return resolve('auto') === 'dark' ? 'light' : 'dark';
        }
        return MODES[(MODES.indexOf(currentPreference) + 1) % MODES.length];
    }

    function updateToggleLabels(preference) {
        var next = nextPreference();
        var label = '切换主题（当前：' + LABELS[preference] + '，点击切换为' + LABELS[next] + '）';
        ['themeToggleNav', 'mobileThemeToggle'].forEach(function (id) {
            var el = document.getElementById(id);
            if (!el) return;
            el.setAttribute('aria-label', label);
            el.setAttribute('title', LABELS[preference]);
        });
    }

    /**
     * 应用主题偏好。
     * @param {string} preference 'light' | 'dark' | 'auto'
     * @param {{persist?: boolean, announce?: boolean}} [options]
     *        persist: 写入 localStorage；announce: 弹 toast 告知切换结果
     */
    function apply(preference, options) {
        var opts = options || {};
        var pref = normalize(preference);
        var effective = resolve(pref);
        var isDark = effective === 'dark';

        currentPreference = pref;
        document.body.classList.toggle('dark-theme', isDark);
        // 供 CSS 图标切换与其他脚本读取（dark-theme 只表示最终效果）
        document.body.dataset.themeMode = pref;
        // 让原生表单控件 / 滚动条也跟随
        document.documentElement.style.colorScheme = isDark ? 'dark' : 'light';

        syncThemeColor(isDark);
        updateToggleLabels(pref);

        if (opts.persist) {
            writeStoredPreference(pref);
        }
        if (opts.announce && typeof window.showAppToast === 'function') {
            window.showAppToast(
                pref === 'auto'
                    ? '已跟随系统（当前' + (isDark ? '暗色' : '亮色') + '）'
                    : '已切换为' + LABELS[pref]
            );
        }

        try {
            document.dispatchEvent(new CustomEvent('themechange', {
                detail: { preference: pref, effective: effective }
            }));
        } catch (error) {
            // 老浏览器不支持 CustomEvent 构造器时忽略
        }

        return { preference: pref, effective: effective };
    }

    window.themeManager = {
        MODES: MODES.slice(),
        getPreference: function () { return currentPreference; },
        getEffective: function () { return resolve(currentPreference); },
        setPreference: function (preference, options) {
            return apply(preference, Object.assign({ persist: true }, options));
        },
        /** 按 亮色 → 暗色 → 跟随系统 → 亮色 循环（跟随系统时先切到相反效果） */
        cycle: function () {
            return apply(nextPreference(), { persist: true, announce: true });
        }
    };

    // 系统配色变化时，仅在「跟随系统」下实时切换
    function handleSystemChange() {
        if (currentPreference === 'auto') {
            apply('auto');
        }
    }

    if (mediaQuery) {
        if (typeof mediaQuery.addEventListener === 'function') {
            mediaQuery.addEventListener('change', handleSystemChange);
        } else if (typeof mediaQuery.addListener === 'function') {
            mediaQuery.addListener(handleSystemChange);
        }
    }

    // 首帧应用：没有存过偏好时按 auto 处理，不写 localStorage
    apply(readStoredPreference());

    // 本脚本在 <body> 开头执行，此时切换按钮还没解析出来；
    // DOM 就绪后再同步一次 aria-label / title 等 UI 状态。
    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', function () {
            apply(currentPreference);
        });
    } else {
        apply(currentPreference);
    }
})();
