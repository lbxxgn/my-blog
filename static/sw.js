/**
 * Service Worker —— 离线兜底 + 静态资源加速
 *
 * 设计原则（重要）：
 * 1. 只对「页面导航」和「同源静态资源」调用 respondWith，其余请求完全不拦截，
 *    避免历史上 `respondWith(fetch())` 在证书未信任 / 断网时 reject 导致
 *    Safari 报 "FetchEvent.respondWith received an error: TypeError: Load failed"。
 * 2. 所有 respondWith 返回的 Promise 都有兜底 Response，绝不 reject。
 * 3. 只缓存公开页面（首页 / 文章 / 归档 / 标签 / 分类 / 作者），
 *    不缓存 /admin、/api、登录态页面。
 * 4. iOS 27 / Safari 27 支持 Service Worker Static Routing API 时，
 *    把离线兜底页交给浏览器直接从 Cache 读取，省掉一次 SW 启动。
 *
 * 修改离线页模板或缓存策略时，请递增下面的 VERSION，让旧缓存整体失效。
 */

const VERSION = '2026-11-29-1';
const STATIC_CACHE = `static-${VERSION}`;
const PAGES_CACHE = `pages-${VERSION}`;
const OFFLINE_URL = '/offline';

const MAX_PAGES = 30;
const MAX_STATIC = 120;

const CACHEABLE_PAGE_PATHS = [
    /^\/$/,
    /^\/post\/[^/]+\/?$/,
    /^\/archive\/?$/,
    /^\/tags\/?$/,
    /^\/tag\/[^/]+\/?$/,
    /^\/category\/[^/]+\/?$/,
    /^\/author\/[^/]+\/?$/
];

self.addEventListener('install', function (event) {
    event.waitUntil((async function () {
        const cache = await caches.open(STATIC_CACHE);
        let offlineCached = false;
        try {
            // cache: 'reload' 确保拿到的是当前部署版本，而不是 HTTP 缓存里的旧页
            await cache.add(new Request(OFFLINE_URL, { cache: 'reload' }));
            offlineCached = true;
        } catch (error) {
            // 预缓存失败不阻塞安装，运行时仍会回退到内联离线响应
        }

        if (offlineCached && typeof event.addRoutes === 'function') {
            try {
                await event.addRoutes([{
                    condition: { urlPattern: OFFLINE_URL, requestMethod: 'GET' },
                    source: { cacheName: STATIC_CACHE }
                }]);
            } catch (error) {
                // 旧实现 / 不支持静态路由时忽略
            }
        }

        await self.skipWaiting();
    })());
});

self.addEventListener('activate', function (event) {
    event.waitUntil((async function () {
        const keys = await caches.keys();
        await Promise.all(keys.map(function (key) {
            if (key !== STATIC_CACHE && key !== PAGES_CACHE) {
                return caches.delete(key);
            }
            return null;
        }));
        await self.clients.claim();
    })());
});

function isCacheablePage(url) {
    return CACHEABLE_PAGE_PATHS.some(function (pattern) {
        return pattern.test(url.pathname);
    });
}

async function trimCache(cacheName, maxEntries) {
    try {
        const cache = await caches.open(cacheName);
        const keys = await cache.keys();
        if (keys.length <= maxEntries) return;
        await Promise.all(
            keys.slice(0, keys.length - maxEntries).map(function (request) {
                return cache.delete(request);
            })
        );
    } catch (error) {
        // 清理失败不影响本次请求
    }
}

function offlineFallback() {
    return new Response(
        '<!DOCTYPE html><html lang="zh-CN"><meta charset="utf-8">' +
        '<meta name="viewport" content="width=device-width,initial-scale=1">' +
        '<title>离线</title><body style="font-family:-apple-system,sans-serif;padding:48px 24px;text-align:center;color:#243447;background:#edf3f8">' +
        '<h1 style="font-size:20px">现在处于离线状态</h1>' +
        '<p style="color:#607086">网络恢复后刷新即可继续阅读。</p></body></html>',
        {
            status: 503,
            headers: { 'Content-Type': 'text/html; charset=utf-8' }
        }
    );
}

async function handleNavigation(request) {
    const cache = await caches.open(PAGES_CACHE);
    const url = new URL(request.url);

    try {
        const response = await fetch(request);
        if (response && response.ok && isCacheablePage(url)) {
            try {
                await cache.put(request, response.clone());
                trimCache(PAGES_CACHE, MAX_PAGES);
            } catch (error) {
                // 存储配额不足时忽略
            }
        }
        return response;
    } catch (error) {
        const cached = await cache.match(request);
        if (cached) return cached;
        return (await caches.match(OFFLINE_URL)) || offlineFallback();
    }
}

async function staleWhileRevalidate(request) {
    const cache = await caches.open(STATIC_CACHE);
    const cached = await cache.match(request);

    const network = fetch(request).then(function (response) {
        if (response && response.ok && response.type === 'basic') {
            cache.put(request, response.clone()).then(function () {
                trimCache(STATIC_CACHE, MAX_STATIC);
            }).catch(function () {});
        }
        return response;
    }).catch(function () {
        return null;
    });

    if (cached) {
        // 有缓存先用缓存，网络更新在后台完成
        network.catch(function () {});
        return cached;
    }

    const fresh = await network;
    return fresh || new Response('', { status: 504, statusText: 'Offline' });
}

self.addEventListener('fetch', function (event) {
    const request = event.request;
    if (request.method !== 'GET') return;

    const url = new URL(request.url);
    if (url.origin !== self.location.origin) return;

    // 登录态 / 接口 / 后台 / 草稿同步不进入缓存
    if (url.pathname.startsWith('/api/') ||
        url.pathname.startsWith('/admin') ||
        url.pathname === '/login' ||
        url.pathname === '/logout' ||
        url.pathname === '/offline') {
        return;
    }

    if (request.mode === 'navigate') {
        event.respondWith(handleNavigation(request));
        return;
    }

    if (request.destination === 'style' ||
        request.destination === 'script' ||
        request.destination === 'image' ||
        request.destination === 'font') {
        event.respondWith(staleWhileRevalidate(request));
    }
});
