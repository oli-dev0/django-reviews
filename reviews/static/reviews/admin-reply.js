(function () {
    'use strict';
    function init() {
        const input = document.getElementById('id_owner_reply');
        const counter = document.getElementById('reply-count');
        const warning = document.getElementById('reply-warning');
        if (!input || !counter || !warning) return;
        let wasInvalid = false;
        function update() {
            const length = window.ReviewText.count(input.value);
            const invalid = length > 1000;
            counter.textContent = `${length} / 1.000 tekens`;
            input.setAttribute('aria-invalid', String(invalid));
            input.setCustomValidity(invalid ? 'Gebruik maximaal 1.000 tekens.' : '');
            if (invalid !== wasInvalid) {
                warning.textContent = invalid ? 'Het antwoord is te lang. Kort het in tot maximaal 1.000 tekens.' : 'Het antwoord past binnen de limiet.';
            }
            wasInvalid = invalid;
        }
        input.addEventListener('input', update);
        update();
    }
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
    else init();
}());
