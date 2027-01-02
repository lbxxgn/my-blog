/**
 * 无限滚动加载
 */
(function() {
    'use strict';

    let isLoading = false;
    let hasMore = true;
    let loadFailed = false;
    let currentPage = 1;
    let observer = null;
    let inflight = null;

    // 常量
    const MOBILE_BREAKPOINT = 768;
    const DEBUG = false;

    function debug(...args) {
        if (DEBUG) console.log('[InfiniteScroll]', ...args);
    }

    // 页面切走 / 重新刷新时取消未完成的翻页请求，避免响应回来时改到旧的列表
    function cancelInflight() {
        if (inflight) {
            inflight.abort();
            inflight = null;
        }
    }

    window.addEventListener('pagehide', cancelInflight);

    document.addEventListener('DOMContentLoaded', function() {
        const container = document.getElementById('posts-container');

        // 只在存在posts-container时初始化
        if (container) {
            initInfiniteScroll();
        }
    });

    // 监听窗口大小变化
    window.addEventListener('resize', function() {
        if (window.innerWidth <= MOBILE_BREAKPOINT && !observer && document.getElementById('posts-container')) {
            initInfiniteScroll();
        }
    });

    function initInfiniteScroll() {
        debug('Initializing...');

        // 隐藏桌面端的加载更多按钮
        const loadMoreBtn = document.getElementById('load-more');
        if (loadMoreBtn) {
            loadMoreBtn.style.display = 'none';
        }

        // 创建加载指示器
        createLoadIndicator();

        // 设置 Intersection Observer
        setupObserver();

        debug('Initialized successfully');
    }

    function buildFeedUrl(page = 1, cursor = null) {
        const currentUrl = new URL(window.location.href);

        // 清除可能存在的旧参数
        currentUrl.searchParams.delete('page');
        currentUrl.searchParams.delete('cursor');

        // 根据分页类型添加参数
        if (cursor) {
            currentUrl.searchParams.set('cursor', cursor);
        } else if (page) {
            currentUrl.searchParams.set('page', page);
        }

        currentUrl.searchParams.set('format', 'json');
        return `${currentUrl.pathname}?${currentUrl.searchParams.toString()}`;
    }

    function createLoadIndicator() {
        const container = document.getElementById('posts-container');
        if (!container) {
            console.error('[InfiniteScroll] posts-container not found!');
            return;
        }

        // 如果已经存在，先删除
        const existing = document.getElementById('loadMoreIndicator');
        if (existing) {
            existing.remove();
        }

        const indicator = document.createElement('div');
        indicator.id = 'loadMoreIndicator';
        indicator.className = 'load-more-indicator';
        indicator.innerHTML = `
            <span class="spinner"></span>
            <span class="load-more-text">加载更多</span>
        `;

        // 添加到容器后面
        container.appendChild(indicator);

        debug('Load indicator created and appended');
    }

    function setupObserver() {
        const indicator = document.getElementById('loadMoreIndicator');
        if (!indicator) {
            console.error('[InfiniteScroll] Load indicator not found for observer!');
            return;
        }

        debug('Setting up observer...');

        observer = new IntersectionObserver(function(entries) {
            entries.forEach(entry => {
                debug('Observer callback:', {
                    isIntersecting: entry.isIntersecting,
                    isLoading: isLoading,
                    hasMore: hasMore
                });

                if (entry.isIntersecting && !isLoading && hasMore) {
                    debug('Triggering loadMorePosts');
                    loadMorePosts();
                }
            });
        }, {
            rootMargin: '200px'
        });

        observer.observe(indicator);
        debug('Observer setup complete');
    }

    async function loadMorePosts() {
        if (isLoading || !hasMore) {
            debug('Skipping load: isLoading=' + isLoading + ', hasMore=' + hasMore);
            return;
        }

        isLoading = true;
        showLoadingIndicator();

        try {
            // 检查是否应该使用游标分页
            const loadMoreBtn = document.getElementById('load-more');
            let url, data;
            // 翻页请求统一走 AppHttp：20s 超时 + 合并取消信号，页面切走时不再等响应
            cancelInflight();
            inflight = new AbortController();
            const requestOptions = { signal: inflight.signal, silent: true };

            if (loadMoreBtn && loadMoreBtn.dataset.cursor) {
                // 游标分页
                debug('Loading posts with cursor:', loadMoreBtn.dataset.cursor);
                url = buildFeedUrl(null, loadMoreBtn.dataset.cursor);
                debug('Fetching:', url);

                data = await AppHttp.json(url, requestOptions);

                if (data.posts && data.posts.length > 0) {
                    appendPosts(data.posts);
                    hasMore = data.has_more;
                    debug('Loaded', data.posts.length, 'posts, hasMore=', hasMore);

                    // 更新下一页的游标
                    if (data.next_cursor) {
                        loadMoreBtn.dataset.cursor = data.next_cursor;
                    } else {
                        loadMoreBtn.disabled = true;
                        loadMoreBtn.textContent = '没有更多了';
                    }
                } else {
                    hasMore = false;
                    loadMoreBtn.disabled = true;
                    loadMoreBtn.textContent = '没有更多了';
                    debug('No more posts');
                }
            } else {
                // 传统OFFSET分页
                debug('Loading page', currentPage + 1);
                currentPage++;
                url = buildFeedUrl(currentPage);
                debug('Fetching:', url);

                data = await AppHttp.json(url, requestOptions);

                if (data.posts && data.posts.length > 0) {
                    appendPosts(data.posts);
                    hasMore = currentPage < data.total_pages;
                    debug('Loaded', data.posts.length, 'posts, hasMore=', hasMore);
                } else {
                    hasMore = false;
                    debug('No more posts');
                }
            }
        } catch (error) {
            if (error && error.cancelled) {
                debug('Load cancelled');
                return;
            }
            console.error('[InfiniteScroll] Failed to load more posts:', error);
            currentPage--; // 回退页码
            loadFailed = true;
        } finally {
            isLoading = false;
            if (loadFailed) {
                loadFailed = false;
                showErrorIndicator();
            } else {
                hideLoadingIndicator();
            }

            if (!hasMore) {
                showNoMoreIndicator();
            }
        }
    }

    function showErrorIndicator() {
        const indicator = document.getElementById('loadMoreIndicator');
        if (!indicator) return;

        indicator.innerHTML = '<button type="button" class="load-more-retry" style="background:none;border:none;color:var(--primary-color,#3498db);cursor:pointer;font-size:inherit;padding:8px 16px;">加载失败，点击重试</button>';
        const retryBtn = indicator.querySelector('.load-more-retry');
        retryBtn.addEventListener('click', function() {
            showLoadingIndicator();
            loadMorePosts();
        });
    }

    function appendPosts(posts) {
        const container = document.getElementById('posts-container');
        if (!container) return;

        // 获取加载指示器
        const indicator = document.getElementById('loadMoreIndicator');

        debug('Appending', posts.length, 'posts');

        // 如果指示器存在，将新文章插入到指示器之前
        // 否则直接添加到容器末尾
        posts.forEach((post, index) => {
            const card = createPostCard(post);

            if (indicator) {
                container.insertBefore(card, indicator);
            } else {
                container.appendChild(card);
            }
        });

        debug('Appended', posts.length, 'posts');
    }

    // 与 templates/index.html 保持一致：a.post-card-link > article.post-card
    function createPostCard(post) {
        const link = document.createElement('a');
        link.className = 'post-card-link';
        link.href = '/post/' + encodeURIComponent(post.id);

        const article = document.createElement('article');
        article.className = 'post-card' + (post.type === 'note' ? ' post-card--note' : '');

        const content = document.createElement('div');
        content.className = 'post-card-content';

        const title = document.createElement('h2');
        if (post.type === 'note') {
            const badge = document.createElement('span');
            badge.className = 'note-badge note-badge-type';
            badge.textContent = '随记';
            title.appendChild(badge);
            title.appendChild(document.createTextNode(' '));
        }
        title.appendChild(document.createTextNode(post.title || ''));
        if (post.access_level === 'private') {
            const privateBadge = document.createElement('span');
            privateBadge.className = 'note-badge note-badge-private';
            privateBadge.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M17 10h-1V7a4 4 0 0 0-8 0v3H7a2 2 0 0 0-2 2v7a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2v-7a2 2 0 0 0-2-2zm-7-3a2 2 0 0 1 4 0v3h-4V7zm2 8.5V19h-2v-3.5a1.5 1.5 0 1 1 2 0z"/></svg>私密';
            title.appendChild(privateBadge);
        }
        content.appendChild(title);

        const meta = document.createElement('div');
        meta.className = 'post-meta';
        if (post.category_name) {
            const category = document.createElement('span');
            category.className = 'post-category';
            category.textContent = post.category_name;
            meta.appendChild(category);
        }
        if (post.author_display_name) {
            const author = document.createElement('span');
            author.textContent = post.author_display_name;
            meta.appendChild(author);
        }
        const time = document.createElement('time');
        time.textContent = formatDate(post.created_at);
        meta.appendChild(time);
        content.appendChild(meta);

        const excerpt = document.createElement('div');
        excerpt.className = 'post-excerpt';
        excerpt.textContent = typeof post.excerpt === 'string' ? post.excerpt : truncateContent(post.content, 160);
        content.appendChild(excerpt);

        article.appendChild(content);

        const imageUrls = Array.isArray(post.image_urls)
            ? post.image_urls.slice(0, 9)
            : extractImageUrls(post.content);
        if (post.type !== 'note' && imageUrls.length > 0) {
            const layout = post.mobile_image_layout || getMobileImageLayout(imageUrls.length);
            article.appendChild(renderPostMedia(imageUrls, layout));
        }

        link.appendChild(article);
        return link;
    }

    function renderPostMedia(imageUrls, imageLayout) {
        const wrap = document.createElement('div');
        wrap.className = 'post-card-media post-card-media--' + imageLayout +
            ' post-card-media--count-' + imageUrls.length;

        imageUrls.forEach(function (url) {
            const item = document.createElement('div');
            item.className = 'post-card-media-item';
            const img = document.createElement('img');
            img.src = url;
            img.alt = '';
            img.loading = 'lazy';
            img.decoding = 'async';
            item.appendChild(img);
            wrap.appendChild(item);
        });

        return wrap;
    }

    function extractImageUrls(content) {
        if (!content || typeof content !== 'string') return [];
        return Array.from(content.matchAll(/<img[^>]+src=["']([^"']+)["']/gi))
            .map(function (match) { return match[1]; })
            .slice(0, 9);
    }

    function getMobileImageLayout(imageCount) {
        if (imageCount <= 1) return 'single';
        if (imageCount <= 4) return 'grid-4';
        if (imageCount <= 6) return 'grid-6';
        return 'grid-9';
    }

    function truncateContent(content, maxLength) {
        if (!content) return '';
        const stripped = String(content).replace(/<[^>]+>/g, ' ');
        const decoder = document.createElement('textarea');
        decoder.innerHTML = stripped;
        const text = decoder.value.replace(/\s+/g, ' ').trim();
        if (text.length <= maxLength) return text;
        return text.substring(0, maxLength) + '...';
    }

    function formatDate(dateStr) {
        const date = SB.parseServerDate(dateStr);
        if (!date) return '';
        const now = new Date();
        const diff = now - date;

        // 1小时内
        if (diff < 60 * 60 * 1000) {
            const mins = Math.floor(diff / (60 * 1000));
            return `${Math.max(1, mins)}分钟前`;
        }

        // 1天内
        if (diff < 24 * 60 * 60 * 1000) {
            const hours = Math.floor(diff / (60 * 60 * 1000));
            return `${hours}小时前`;
        }

        // 1周内
        if (diff < 7 * 24 * 60 * 60 * 1000) {
            const days = Math.floor(diff / (24 * 60 * 60 * 1000));
            return `${days}天前`;
        }

        // 显示本地日期
        return SB.formatLocalDate(dateStr);
    }

    function showLoadingIndicator() {
        const indicator = document.getElementById('loadMoreIndicator');
        if (indicator) {
            indicator.style.display = 'flex';
            indicator.innerHTML = `
                <span class="spinner" style="display: inline-block; width: 20px; height: 20px; border: 2px solid #f3f3f3; border-top: 2px solid #3498db; border-radius: 50%; animation: spin 1s linear infinite;"></span>
                <span style="margin-left: 10px;">加载中...</span>
            `;
        }
    }

    function hideLoadingIndicator() {
        const indicator = document.getElementById('loadMoreIndicator');
        if (indicator) {
            // 保持指示器可见，这样观察器可以继续监控
            // 只有在没有更多内容时才改变文字
            if (hasMore) {
                indicator.innerHTML = `
                    <span style="display: inline-block; width: 20px; height: 20px;"></span>
                    <span style="margin-left: 10px;">加载更多</span>
                `;
            }
        }
    }

    function showNoMoreIndicator() {
        const indicator = document.getElementById('loadMoreIndicator');
        if (indicator) {
            indicator.innerHTML = '<span>没有更多了</span>';
            indicator.style.display = 'flex';
        }
    }

    async function refreshPosts() {
        const container = document.getElementById('posts-container');
        if (!container) {
            return false;
        }

        try {
            if (observer) {
                observer.disconnect();
                observer = null;
            }

            cancelInflight();
            inflight = new AbortController();
            const data = await AppHttp.json(buildFeedUrl(1), {
                headers: {
                    'X-Requested-With': 'XMLHttpRequest'
                },
                signal: inflight.signal,
                silent: true
            });
            const posts = Array.isArray(data.posts) ? data.posts : [];

            container.innerHTML = '';
            currentPage = 1;
            hasMore = currentPage < (data.total_pages || 1);
            isLoading = false;

            // 重置加载更多按钮的游标/状态，避免刷新后用过期游标跳过新文章
            const loadMoreBtn = document.getElementById('load-more');
            if (loadMoreBtn) {
                delete loadMoreBtn.dataset.cursor;
                if (data.next_cursor) {
                    loadMoreBtn.dataset.cursor = data.next_cursor;
                }
                loadMoreBtn.disabled = false;
            }

            if (posts.length === 0) {
                container.innerHTML = '<div class="empty-state"><p>还没有发布任何文章。</p></div>';
                return true;
            }

            posts.forEach(post => {
                container.appendChild(createPostCard(post));
            });

            if (hasMore) {
                createLoadIndicator();
                setupObserver();
            }

            return true;
        } catch (error) {
            console.error('[InfiniteScroll] Failed to refresh posts:', error);
            return false;
        }
    }

    window.InfiniteScroll = {
        reset: function() {
            currentPage = 1;
            hasMore = true;
            isLoading = false;
        },
        loadMore: loadMorePosts,
        refresh: refreshPosts,
        cancel: cancelInflight,
        destroy: function() {
            cancelInflight();
            if (observer) {
                observer.disconnect();
                observer = null;
            }
        }
    };

})();
