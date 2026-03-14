/* ============================================
   VolunMatch — Script
   ============================================ */

// --- Navbar scroll effect ---
(function() {
    const navbar = document.getElementById('navbar');
    if (!navbar) return;

    function onScroll() {
        if (window.scrollY > 40) {
            navbar.classList.add('scrolled');
        } else {
            navbar.classList.remove('scrolled');
        }
    }

    window.addEventListener('scroll', onScroll, { passive: true });
    onScroll();
})();

// --- Mobile nav toggle ---
(function() {
    const toggle = document.getElementById('navToggle');
    const menu = document.getElementById('navMenu');
    if (!toggle || !menu) return;

    toggle.addEventListener('click', function() {
        menu.classList.toggle('open');
        toggle.classList.toggle('active');
    });

    // Close on link click
    menu.querySelectorAll('a').forEach(function(link) {
        link.addEventListener('click', function() {
            menu.classList.remove('open');
            toggle.classList.remove('active');
        });
    });
})();

// --- Scroll reveal animations ---
(function() {
    var reveals = document.querySelectorAll('.reveal');
    if (!reveals.length) return;

    function checkReveal() {
        var windowHeight = window.innerHeight;
        reveals.forEach(function(el) {
            var top = el.getBoundingClientRect().top;
            if (top < windowHeight - 80) {
                el.classList.add('visible');
            }
        });
    }

    window.addEventListener('scroll', checkReveal, { passive: true });
    checkReveal();
})();

// --- Counter animation for stats ---
(function() {
    var counters = document.querySelectorAll('.counter');
    if (!counters.length) return;
    var animated = false;

    function animateCounters() {
        if (animated) return;

        var first = counters[0];
        var top = first.getBoundingClientRect().top;
        if (top > window.innerHeight - 60) return;

        animated = true;

        counters.forEach(function(counter) {
            var target = parseInt(counter.getAttribute('data-target'), 10);
            var suffix = target >= 100 ? '+' : '%';
            var duration = 2000;
            var startTime = null;

            function step(timestamp) {
                if (!startTime) startTime = timestamp;
                var progress = Math.min((timestamp - startTime) / duration, 1);
                // Ease out
                var eased = 1 - Math.pow(1 - progress, 3);
                var current = Math.floor(eased * target);

                counter.textContent = current.toLocaleString() + suffix;

                if (progress < 1) {
                    requestAnimationFrame(step);
                } else {
                    counter.textContent = target.toLocaleString() + suffix;
                }
            }

            requestAnimationFrame(step);
        });
    }

    window.addEventListener('scroll', animateCounters, { passive: true });
    animateCounters();
})();

// --- Active nav link ---
(function() {
    var path = window.location.pathname;
    var navLinks = document.querySelectorAll('.nav-menu a');
    navLinks.forEach(function(link) {
        if (link.getAttribute('href') === path) {
            link.style.fontWeight = '700';
        }
    });
})();

// --- Auto-dismiss flash messages ---
(function() {
    var flashes = document.querySelectorAll('.flash-message');
    flashes.forEach(function(flash) {
        setTimeout(function() {
            flash.style.transition = 'opacity 0.4s, transform 0.4s';
            flash.style.opacity = '0';
            flash.style.transform = 'translateX(40px)';
            setTimeout(function() { flash.remove(); }, 400);
        }, 5000);
    });
})();

// --- Smooth scrolling for anchor links ---
document.querySelectorAll('a[href^="#"]').forEach(function(anchor) {
    anchor.addEventListener('click', function(e) {
        e.preventDefault();
        var target = document.querySelector(this.getAttribute('href'));
        if (target) {
            target.scrollIntoView({ behavior: 'smooth' });
        }
    });
});
