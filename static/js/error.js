// Error page: "GO BACK" button behavior.
// Prefers in-app history navigation when the referrer is same-origin,
// otherwise falls back to the home page.
(function () {
    function goBack() {
        var origin = window.location.origin;
        var referrer = document.referrer || '';
        if (referrer.indexOf(origin) === 0) {
            window.history.back();
        } else {
            window.location.href = '/';
        }
    }
    var btn = document.getElementById('error-go-back-btn');
    if (btn) {
        btn.addEventListener('click', goBack);
    }
})();
