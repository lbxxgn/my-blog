(function (global) {
    'use strict';

    document.addEventListener('DOMContentLoaded', function () {
        var page = document.getElementById('companion-admin-page');
        if (!page || !global.Companion) return;
        var urls = page.dataset;
        var profileRoot = page.querySelector('[data-companion-profile]');
        global.Companion.bindProfile(profileRoot);

        var settingsForm = document.getElementById('companion-settings-form');
        if (settingsForm) {
            settingsForm.addEventListener('submit', async function (event) {
                event.preventDefault();
                var status = document.getElementById('companion-settings-status');
                var button = settingsForm.querySelector('button[type="submit"]');
                button.disabled = true;
                status.textContent = '正在保存…';
                try {
                    await global.Companion.request(urls.settingsUrl, global.Companion.jsonOptions('POST', {
                        enabled: settingsForm.elements.enabled.checked,
                        include_private: settingsForm.elements.include_private.checked,
                        include_unpublished: settingsForm.elements.include_unpublished.checked
                    }));
                    status.textContent = '已保存，正在刷新…';
                    global.setTimeout(function () { global.location.reload(); }, 300);
                } catch (error) {
                    status.textContent = error.message;
                    button.disabled = false;
                }
            });
        }

        var bootstrapButton = document.getElementById('companion-bootstrap');
        if (bootstrapButton) {
            bootstrapButton.addEventListener('click', async function () {
                var status = document.getElementById('companion-bootstrap-status');
                bootstrapButton.disabled = true;
                status.textContent = '正在安排近期记录分析和完整画像归纳…';
                try {
                    var data = await global.Companion.request(urls.bootstrapUrl, global.Companion.jsonOptions('POST', {}));
                    status.textContent = data.queued
                        ? '已加入 ' + data.queued + ' 篇新记录分析，随后会自动生成完整画像。页面上的画像完成后会自动刷新。'
                        : '近期记录线索已是最新，已安排重新归纳完整画像。';
                    if (profileRoot && profileRoot.companionProfile) {
                        global.setTimeout(function () { profileRoot.companionProfile.refresh(); }, 800);
                    }
                } catch (error) {
                    status.textContent = error.message;
                } finally {
                    bootstrapButton.disabled = false;
                }
            });
        }

        document.querySelectorAll('[data-memory-status]').forEach(function (button) {
            button.addEventListener('click', async function () {
                var card = button.closest('[data-memory-id]');
                var memoryId = card.dataset.memoryId;
                var status = button.dataset.memoryStatus;
                card.querySelectorAll('button').forEach(function (item) { item.disabled = true; });
                try {
                    await global.Companion.request(urls.memoryUrl + '/' + memoryId,
                        global.Companion.jsonOptions('PATCH', { status: status }));
                    if (status === 'rejected') {
                        card.remove();
                        global.Companion.toast('这条不准确的理解已排除');
                    } else {
                        card.className = 'companion-memory is-' + status;
                        card.querySelector('.companion-memory-status').textContent =
                            status === 'confirmed' ? '已确认' : '过去的理解';
                        global.Companion.toast(status === 'confirmed'
                            ? '已记住你的确认，下次画像会参考'
                            : '已标记为过去的理解，画像会体现这个变化');
                    }
                    global.setTimeout(function () {
                        if (profileRoot && profileRoot.companionProfile) profileRoot.companionProfile.refresh();
                    }, 300);
                } catch (error) {
                    global.Companion.toast(error.message, 'error');
                } finally {
                    if (card.isConnected) {
                        card.querySelectorAll('button').forEach(function (item) { item.disabled = false; });
                    }
                }
            });
        });

        document.querySelectorAll('[data-memory-delete]').forEach(function (button) {
            button.addEventListener('click', async function () {
                if (!global.confirm('确定删除这条理解及其原文关联吗？原始记录不会被删除。')) return;
                var card = button.closest('[data-memory-id]');
                try {
                    await global.Companion.request(urls.memoryUrl + '/' + card.dataset.memoryId,
                        global.Companion.jsonOptions('DELETE'));
                    card.remove();
                    global.Companion.toast('这条线索已删除');
                    if (profileRoot && profileRoot.companionProfile) profileRoot.companionProfile.refresh();
                } catch (error) {
                    global.Companion.toast(error.message, 'error');
                }
            });
        });

        var reviewButton = document.getElementById('companion-review-generate');
        var reviewStatus = document.getElementById('companion-review-status');
        var pollTimer = null;

        async function pollReview() {
            try {
                var data = await global.Companion.request(urls.reviewUrl);
                var review = data.review;
                if (!review || review.status === 'pending' || review.status === 'running') {
                    reviewStatus.textContent = '正在阅读本月记录并生成回顾…';
                    pollTimer = global.setTimeout(pollReview, 1500);
                    return;
                }
                if (review.status === 'done') {
                    reviewStatus.textContent = '本月回顾已生成，正在刷新…';
                    global.setTimeout(function () { global.location.reload(); }, 400);
                    return;
                }
                reviewStatus.textContent = review.error || '生成失败，请稍后重试';
                reviewButton.disabled = false;
            } catch (error) {
                reviewStatus.textContent = error.message;
                reviewButton.disabled = false;
            }
        }

        if (reviewButton) {
            reviewButton.addEventListener('click', async function () {
                if (pollTimer) global.clearTimeout(pollTimer);
                reviewButton.disabled = true;
                reviewStatus.textContent = '正在加入月度回顾任务…';
                try {
                    await global.Companion.request(urls.reviewGenerateUrl, global.Companion.jsonOptions('POST', {}));
                    await pollReview();
                } catch (error) {
                    reviewStatus.textContent = error.message;
                    reviewButton.disabled = false;
                }
            });
            var currentReview = document.getElementById('companion-current-review');
            if (currentReview && (currentReview.dataset.reviewStatus === 'pending' || currentReview.dataset.reviewStatus === 'running')) {
                reviewButton.disabled = true;
                pollReview();
            }
        }
    });
})(window);
