/* Server-relative duration avoids depending on the viewer's wall clock. */
(function () {
    const started = performance.now();
    const notices = Array.from(document.querySelectorAll('.split-notice'));
    function expire() {
        const elapsed = performance.now() - started;
        notices.forEach(function (notice) {
            if (elapsed >= Number(notice.dataset.remainingMs)) notice.remove();
        });
    }
    notices.forEach(function (notice) {
        setTimeout(expire, Math.max(0, Number(notice.dataset.remainingMs)));
    });
    document.addEventListener('visibilitychange', expire);
    window.addEventListener('pageshow', expire);
    expire();
}());
