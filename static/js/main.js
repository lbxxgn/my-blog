// 头部随滚动显隐（rAF 节流 + 方向滞回，避免滚动时来回抖动）
(function () {
    const header = document.querySelector('header');
    if (!header) return;
    // 后台页面保持导航常驻，避免滚动时头部隐藏/出现造成页面视觉抖动
    if (document.body && document.body.dataset.page === 'admin') return;

    const scrollThreshold = 120; // 超过该距离才开始隐藏
    const directionThreshold = 8; // 方向变化需超过该距离才切换，防抖
    let lastScrollTop = 0;
    let ticking = false;

    function updateHeader() {
        ticking = false;
        const scrollTop = Math.max(0, window.pageYOffset || document.documentElement.scrollTop || 0);
        const delta = scrollTop - lastScrollTop;

        if (scrollTop <= scrollThreshold) {
            header.classList.remove('header-hidden');
        } else if (delta > directionThreshold) {
            header.classList.add('header-hidden');
        } else if (delta < -directionThreshold) {
            header.classList.remove('header-hidden');
        }
        lastScrollTop = scrollTop;
    }

    window.addEventListener('scroll', function () {
        if (!ticking) {
            ticking = true;
            window.requestAnimationFrame(updateHeader);
        }
    }, { passive: true });
})();

// 移动端汉堡菜单
(function () {
    const hamburger = document.getElementById('hamburger');
    const navLinks = document.getElementById('navLinks');
    if (!hamburger || !navLinks) return;

    function closeMenu() {
        hamburger.classList.remove('active');
        navLinks.classList.remove('active');
        document.body.style.overflow = '';
    }

    hamburger.addEventListener('click', function () {
        hamburger.classList.toggle('active');
        navLinks.classList.toggle('active');
        document.body.style.overflow = navLinks.classList.contains('active') ? 'hidden' : '';
    });

    navLinks.querySelectorAll('a').forEach(function (link) {
        link.addEventListener('click', closeMenu);
    });

    document.addEventListener('click', function (event) {
        const isClickInsideNav = navLinks.contains(event.target);
        const isClickOnHamburger = hamburger.contains(event.target);
        if (!isClickInsideNav && !isClickOnHamburger && navLinks.classList.contains('active')) {
            closeMenu();
        }
    });

    window.addEventListener('resize', function () {
        if (window.innerWidth > 768 && navLinks.classList.contains('active')) {
            closeMenu();
        }
    });
})();
