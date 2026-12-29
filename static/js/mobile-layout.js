(function () {
    'use strict';

    var currentPage = 'home';
    var currentMyPostsTab = 'published';
    var currentMyPostsPage = 1;
    var myPostsLoading = false;

    document.addEventListener('DOMContentLoaded', function () {
        initBottomNavigation();
        initDoubleTapToTop();
        initMobileLayout();
        initMyPostsTabs();
        initMyPostsActions();
        initProfileAdminLink();
    });

    function initBottomNavigation() {
        document.querySelectorAll('.nav-item[data-page]').forEach(function (item) {
            item.addEventListener('click', function (e) {
                var page = this.getAttribute('data-page');
                if (page === 'publish') {
                    e.preventDefault();
                    if (typeof window.openMobileEditor === 'function') window.openMobileEditor();
                    return;
                }
                if (page === 'home' && window.location.pathname !== '/') return;
                e.preventDefault();
                if (page !== currentPage) {
                    setActiveNavItem(page);
                    switchPage(page);
                }
            });
        });
    }

    function setActiveNavItem(page) {
        document.querySelectorAll('.nav-item[data-page]').forEach(function (item) {
            item.classList.remove('active');
            if (item.getAttribute('data-page') === page) item.classList.add('active');
        });
        currentPage = page;
    }

    function switchPage(page, fromPop) {
        if (window.innerWidth > 768) return;
        document.querySelectorAll('.mobile-page').forEach(function (p) { p.classList.remove('is-active'); });
        var targetPage = document.querySelector('.mobile-page[data-page="' + page + '"]');
        if (targetPage) targetPage.classList.add('is-active');
        if (page === 'my-posts') loadMyPosts(currentMyPostsTab, 1, false);
        if (!fromPop && targetPage) {
            try { history.pushState({ mbPage: page }, ''); } catch (err) {}
        }
    }

    window.addEventListener('popstate', function (e) {
        var page = (e.state && e.state.mbPage) || 'home';
        if (window.innerWidth <= 768 && page !== currentPage) {
            setActiveNavItem(page);
            switchPage(page, true);
        }
    });

    function initDoubleTapToTop() {
        var lastTap = 0;
        var homeNav = document.querySelector('.nav-item[data-page="home"]');
        if (homeNav) {
            homeNav.addEventListener('click', function (e) {
                var now = Date.now();
                if (now - lastTap < 300) {
                    e.preventDefault();
                    scrollToTop();
                }
                lastTap = now;
            });
        }
    }

    function scrollToTop() {
        window.scrollTo({ top: 0, behavior: 'smooth' });
    }

    function initMobileLayout() {
        if (window.innerWidth <= 768) enableMobileLayout();
        window.addEventListener('resize', function () {
            if (window.innerWidth <= 768) enableMobileLayout();
            else disableMobileLayout();
        });
        if (window.innerWidth <= 768) setActiveNavItem('home');
    }

    function syncMyPostsTabButtons(tab) {
        document.querySelectorAll('.mobile-posts-tab').forEach(function (btn) {
            btn.classList.toggle('active', btn.getAttribute('data-tab') === tab);
        });
    }

    function initMyPostsTabs() {
        var tabButtons = document.querySelectorAll('.mobile-posts-tab');
        if (!tabButtons.length) return;
        tabButtons.forEach(function (button) {
            button.addEventListener('click', function () {
                var tab = this.getAttribute('data-tab') || 'published';
                if (myPostsLoading) return;
                currentMyPostsTab = tab;
                syncMyPostsTabButtons(tab);
                loadMyPosts(tab, 1, false);
            });
        });
    }

    function initMyPostsActions() {
        var container = document.getElementById('my-posts-list');
        if (!container) return;
        container.addEventListener('click', function (e) {
            var moreBtn = e.target.closest('.my-posts-more-btn');
            if (moreBtn) {
                e.preventDefault();
                if (!myPostsLoading && !moreBtn.disabled) {
                    loadMyPosts(currentMyPostsTab, currentMyPostsPage + 1, true);
                }
                return;
            }
            var btn = e.target.closest('.my-post-delete-btn');
            if (!btn) return;
            e.preventDefault();
            confirmDeletePost(Number(btn.getAttribute('data-post-id')), btn.getAttribute('data-post-title') || '');
        });
    }

    function updateMyPostsPager(pagerEl, data) {
        if (!pagerEl) return;
        pagerEl.textContent = '';
        var total = Number(data.total || 0);
        var page = Number(data.page || 1);
        var totalPages = Number(data.total_pages || 1);
        var shown = Math.min(total, page * Number(data.per_page || 10));
        var hasMore = data.has_more !== undefined ? !!data.has_more : page < totalPages;
        if (total <= 0) return;

        if (hasMore) {
            var btn = document.createElement('button');
            btn.type = 'button';
            btn.className = 'my-posts-more-btn';
            btn.textContent = '加载更多';
            pagerEl.appendChild(btn);
        }
        var hint = document.createElement('p');
        hint.className = 'my-posts-pager-hint';
        hint.textContent = hasMore
            ? ('已显示 ' + shown + ' / 共 ' + total + ' 篇')
            : ('已显示全部 ' + total + ' 篇');
        pagerEl.appendChild(hint);
    }

    async function loadMyPosts(tab, page, append) {
        var container = document.getElementById('my-posts-list');
        if (!container || myPostsLoading) return;
        page = Math.max(1, Number(page || 1));
        append = append === true && page > 1;
        if (!append) currentMyPostsTab = tab;

        myPostsLoading = true;
        var existingMoreBtn = container.querySelector('.my-posts-more-btn');
        if (existingMoreBtn) {
            existingMoreBtn.disabled = true;
            existingMoreBtn.textContent = '加载中…';
        }

        try {
            if (!append) {
                container.innerHTML = '<p style="text-align: center; color: var(--text-secondary); padding: 40px 0;">加载中...</p>';
            }
            var response = await AppHttp.request(
                '/mobile/my-posts?tab=' + encodeURIComponent(tab) + '&page=' + page + '&per_page=10',
                { acceptErrors: true, silent: true }
            );
            var data = await response.json();
            if (response.status === 401) {
                container.innerHTML = '<p style="text-align: center; color: var(--text-secondary); padding: 40px 0;"><a href="/login" style="color: var(--primary-color);">登录后查看 →</a></p>';
                return;
            }
            if (!response.ok || data.success === false) {
                throw new Error(data.message || data.error || '加载失败');
            }

            if (!append) {
                if (!data.posts || data.posts.length === 0) {
                    container.innerHTML = '<p style="text-align: center; color: var(--text-secondary); padding: 40px 0;">' + (tab === 'drafts' ? '还没有草稿' : '还没有已发布文章') + '</p>';
                    return;
                }
                container.innerHTML = '<div class="posts-list" id="my-posts-items"></div><div class="my-posts-pager" id="my-posts-pager"></div>';
                currentMyPostsPage = Number(data.page || 1);
                var itemsEl = document.getElementById('my-posts-items');
                itemsEl.innerHTML = data.posts.map(renderMyPostItem).join('');
                updateMyPostsPager(document.getElementById('my-posts-pager'), data);
            } else {
                var items = container.querySelector('#my-posts-items') || container.querySelector('.posts-list');
                var pager = container.querySelector('#my-posts-pager');
                if (data.posts && data.posts.length) {
                    items.insertAdjacentHTML('beforeend', data.posts.map(renderMyPostItem).join(''));
                    currentMyPostsPage = Number(data.page || page);
                } else if (pager) {
                    pager.textContent = '';
                }
                if (pager) updateMyPostsPager(pager, data);
            }
        } catch (error) {
            console.error('Failed to load my posts:', error);
            if (!append) {
                container.innerHTML = '<p style="text-align: center; color: var(--text-secondary); padding: 40px 0;">加载失败，请稍后重试</p>';
            } else {
                showToast('加载下一页失败，请重试');
                updateMyPostsPagerRetry(container);
            }
        } finally {
            myPostsLoading = false;
        }
    }

    function updateMyPostsPagerRetry(container) {
        var pager = container.querySelector('#my-posts-pager');
        if (!pager) return;
        var btn = pager.querySelector('.my-posts-more-btn');
        if (btn) {
            btn.disabled = false;
            btn.textContent = '重试加载';
        }
    }

    function renderMyPostItem(post) {
        const title = SB.escapeHtml(post.title || '无标题');
        const category = post.category_name ? `<span class="post-category">${SB.escapeHtml(post.category_name)}</span>` : '';
        const status = post.is_published ? '已发布' : '草稿';
        const access = formatAccess(post.access_level);
        const editHref = `/admin/edit/${post.id}`;
        const href = post.is_published ? `/post/${post.id}` : editHref;
        const excerpt = typeof post.excerpt === 'string' ? post.excerpt : truncateContent(post.content || '', 100);
        return `<article class="post-card"><a href="${href}" class="post-card-link"><div class="post-card-content"><h2>${title}</h2><div class="post-excerpt">${SB.escapeHtml(excerpt)}</div><div class="post-meta"><span>${status}</span>${category}<span>${access}</span><time>${SB.formatLocalDate(post.created_at)}</time></div></div></a><div class="my-post-actions"><a href="${editHref}" class="my-post-edit-btn" aria-label="编辑文章">✎ 编辑</a><button type="button" class="my-post-delete-btn" data-post-id="${post.id}" data-post-title="${SB.escapeHtml(post.title || '无标题')}" aria-label="删除文章">🗑 删除</button></div></article>`;
    }

    function truncateContent(content, maxLength) {
        const stripped = String(content || '').replace(/<[^>]+>/g, ' ');
        const decoder = document.createElement('textarea');
        decoder.innerHTML = stripped;
        const text = decoder.value.replace(/\s+/g, ' ').trim();
        if (text.length <= maxLength) return text;
        return `${text.slice(0, maxLength)}...`;
    }

    function formatAccess(accessLevel) {
        const accessMap = { public: '公开', login: '登录可见', password: '密码保护', private: '私密' };
        return accessMap[accessLevel] || '公开';
    }

    function enableMobileLayout() {
        document.body.classList.add('mobile-layout-active');
    }

    function disableMobileLayout() {
        document.body.classList.remove('mobile-layout-active');
    }

    function confirmDeletePost(postId, postTitle) {
        const modal = document.createElement('div');
        modal.className = 'delete-confirm-modal';
        modal.innerHTML = `<div class="delete-confirm-content"><div class="delete-confirm-icon">🗑</div><h3>确认删除文章</h3><p>确定要删除文章《${SB.escapeHtml(postTitle)}》吗？</p><p class="delete-confirm-warning">此操作无法撤销</p><div class="delete-confirm-actions"><button class="delete-confirm-btn delete-confirm-btn-cancel" onclick="closeDeleteModal()">取消</button><button class="delete-confirm-btn delete-confirm-btn-confirm" onclick="deletePost(${postId})">确认删除</button></div></div>`;
        modal.addEventListener('click', function (e) {
            if (e.target === modal) closeDeleteModal();
        });
        document.body.appendChild(modal);
        setTimeout(function () { modal.classList.add('show'); }, 10);
        window.deleteModal = modal;
    }

    function closeDeleteModal() {
        if (window.deleteModal) {
            window.deleteModal.classList.remove('show');
            setTimeout(function () {
                if (window.deleteModal && window.deleteModal.parentNode) {
                    window.deleteModal.parentNode.removeChild(window.deleteModal);
                }
                window.deleteModal = null;
            }, 300);
        }
    }

    async function deletePost(postId) {
        try {
            const csrfToken = document.querySelector('meta[name="csrf_token"]')?.getAttribute('content') || '';
            const response = await AppHttp.request(`/admin/delete/${postId}`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken },
                acceptErrors: true,
                silent: true
            });
            const data = await response.json();
            if (data.success) {
                closeDeleteModal();
                showToast('文章已删除');
                loadMyPosts(currentMyPostsTab, 1, false);
            } else {
                showToast('删除失败：' + (data.error || '未知错误'));
            }
        } catch (error) {
            console.error('Failed to delete post:', error);
            showToast('删除失败，请稍后重试');
        }
    }

    function showToast(message) {
        SB.showToast(message);
    }

    function initProfileAdminLink() {
        const link = document.querySelector('.profile-link-admin');
        if (!link) return;
        link.addEventListener('click', function (e) {
            if (window.innerWidth <= 768) {
                e.preventDefault();
                setActiveNavItem('my-posts');
                switchPage('my-posts');
            }
        });
    }

    window.MobileLayout = { setActiveNavItem, switchPage, scrollToTop, loadMyPosts };
    window.confirmDeletePost = confirmDeletePost;
    window.closeDeleteModal = closeDeleteModal;
    window.deletePost = deletePost;
})();
