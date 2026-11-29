/**
 * 首帧前应用主题，避免暗色闪烁（FOUC）。
 *
 * 必须同步加载（不要加 defer），并在 <body> 开头执行：
 * 提前给 body 加上 dark-theme，后续样式才会按暗色渲染。
 * 与 base.js 的主题切换逻辑保持同一数据源（localStorage.theme）。
 */
(function () {
    'use strict';

    var THEME_COLORS = {
        light: '#edf3f8',
        dark: '#0b1220'
    };

    /**
     * 同步 iOS Safari 工具栏 / 窗口底色。
     * 主屏 Web App 的状态栏样式由 apple-mobile-web-app-status-bar-style 固定在
     * 安装时，无法随主题切换；浏览器内则由 theme-color 决定。
     * 站点主题由 localStorage 控制，可能和系统配色不一致，因此不能只靠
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

    try {
        var theme = localStorage.getItem('theme');
        if (theme !== 'dark' && theme !== 'light') {
            theme = (window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches)
                ? 'dark'
                : 'light';
        }
        if (theme === 'dark') {
            document.body.classList.add('dark-theme');
        }
        syncThemeColor(theme === 'dark');
    } catch (error) {
        // localStorage 不可用（隐私模式等）时退回系统配色
        syncThemeColor(
            !!(window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches)
        );
    }
})();
