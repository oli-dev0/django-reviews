(function (root) {
    'use strict';

    function responseKind(response, formURL, successURL) {
        const type = (response.headers.get('content-type') || '').split(';')[0].trim().toLowerCase();
        if (type !== 'text/html') return 'unexpected';
        if (response.redirected && response.status === 200 && response.url === successURL) return 'success';
        if (!response.redirected && response.url === formURL && [200, 429, 503].includes(response.status)) return 'form';
        return 'unexpected';
    }
    if (typeof module !== 'undefined' && module.exports) {
        module.exports = { responseKind };
        return;
    }
    if (!root.fetch || !root.AbortController || !root.ReviewText || !root.HTMLDialogElement) return;

    const status = document.getElementById('review-submit-status');
    const dialog = document.getElementById('review-language-dialog');
    if (!status || !dialog) return;
    let active = null;
    let languageURL = null;
    let languageTrigger = null;
    let pendingSuccess = null;

    function init(form) {
        if (!form || form.dataset.enhanced) return;
        form.dataset.enhanced = 'true';
        form.querySelectorAll('[data-review-limit]').forEach(input => {
            const limit = Number(input.dataset.reviewLimit);
            const counter = document.getElementById(`${input.id}_count`);
            const warning = document.getElementById(`${input.id}_length_error`);
            const serverError = document.getElementById(`${input.id}_error`);
            let serverInvalid = !serverError.hidden;
            let wasLong = false;
            function update(edited = false) {
                // Shared Python strip/newline/code-point semantics; never truncate pasted text.
                const count = root.ReviewText.count(input.value);
                const tooLong = count > limit;
                const lengthMessage = form.dataset.lengthLabel.replace('{limit}', limit);
                counter.textContent = form.dataset.countLabel.replace('{count}', count).replace('{limit}', limit);
                counter.hidden = false;
                input.setCustomValidity(tooLong ? lengthMessage : input.required && !count ? form.dataset.requiredLabel : '');
                if (edited) {
                    serverInvalid = false;
                    serverError.hidden = true;
                }
                input.setAttribute('aria-invalid', String(tooLong || serverInvalid));
                // The counter is not a live region; announce only transitions over the limit.
                if (tooLong !== wasLong) warning.textContent = tooLong ? lengthMessage : '';
                wasLong = tooLong;
            }
            input.addEventListener('input', () => update(true));
            input.addEventListener('review:recount', () => update());
            update();
        });
        form.addEventListener('submit', submit);
    }

    function restore(request) {
        if (request.restored) return;
        request.restored = true;
        request.controls.forEach(([control, disabled]) => { control.disabled = disabled; });
        request.form.removeAttribute('aria-busy');
        clearTimeout(request.timer);
    }

    async function submit(event) {
        const form = event.currentTarget;
        if (event.submitter?.name === 'target_language') {
            event.preventDefault();
            event.submitter.click();
            return;
        }
        // Keep the server's explicit no-script Stay flow available if this page came from it.
        if (event.submitter && event.submitter.value === 'stay') return;
        event.preventDefault();
        if (active || dialog.open) return;
        const formURL = new URL(form.action, location.href);
        const successURL = new URL(form.dataset.successUrl, location.href);
        if (formURL.origin !== location.origin || successURL.origin !== location.origin) return;
        // FormData must capture every value and CSRF/signed token before controls freeze.
        const body = new FormData(form);
        body.set('intent', 'submit');
        const request = {
            form,
            controller: new AbortController(),
            controls: Array.from(form.querySelectorAll('input, textarea, select, button')).map(control => [control, control.disabled]),
        };
        active = request;
        request.controls.forEach(([control]) => { control.disabled = true; });
        form.setAttribute('aria-busy', 'true');
        status.textContent = status.dataset.progress;
        request.timer = setTimeout(() => request.controller.abort(), 20000);
        try {
            const response = await fetch(formURL.href, {
                method: 'POST', body, credentials: 'same-origin', mode: 'same-origin',
                redirect: 'follow', cache: 'no-store', signal: request.controller.signal,
            });
            if (active !== request) return;
            const kind = responseKind(response, formURL.href, successURL.href);
            if (kind === 'success') {
                if (dialog.open) pendingSuccess = successURL.href;
                else location.assign(successURL.href);
                status.textContent = '';
                return;
            }
            if (response.status === 403) {
                status.textContent = status.dataset.reload;
                if (!dialog.open) status.focus();
                return;
            }
            if (kind !== 'form') throw new Error('Unexpected review response');
            const html = await response.text();
            if (active !== request) return;
            const page = new DOMParser().parseFromString(html, 'text/html');
            const regions = page.querySelectorAll('#review-form-region[data-review-form-region]');
            const region = regions[0];
            const next = region && region.querySelector('#review-form');
            if (regions.length !== 1 || !next || region.querySelectorAll('form').length !== 1 ||
                new URL(next.getAttribute('action'), formURL).href !== formURL.href ||
                new URL(next.dataset.successUrl, formURL).href !== successURL.href ||
                !next.querySelector('[name="form_token"]')?.value ||
                !next.querySelector('[name="csrfmiddlewaretoken"]')?.value ||
                !next.querySelector('#id_text') || !next.querySelector('#id_car_description') ||
                region.querySelector('script, iframe, object, embed, base')) {
                throw new Error('Missing review form');
            }
            // Only this Django-rendered same-origin region is inserted; fetched scripts never run.
            document.getElementById('review-form-region').replaceWith(region);
            init(next);
            status.textContent = '';
            const feedback = region.querySelector('#review-errors');
            if (feedback && !dialog.open) feedback.focus();
        } catch (_error) {
            if (active === request) {
                // An uncertain POST may already be accepted. Keep the DOM/nonce for explicit retry.
                status.textContent = status.dataset.retry;
                if (!dialog.open) status.focus();
            }
        } finally {
            restore(request);
            if (active === request) active = null;
        }
    }

    document.addEventListener('click', event => {
        const trigger = event.target.closest('[data-review-language-url]');
        if (!trigger) return;
        event.preventDefault();
        const url = new URL(trigger.dataset.reviewLanguageUrl, location.href);
        if (url.origin !== location.origin) return;
        const form = document.getElementById('review-form');
        const populated = form.querySelector('input[name="rating"]:checked') ||
            Array.from(form.querySelectorAll('[data-review-limit], [name="verification_answer"]')).some(input => input.value !== '');
        if (!active && !populated) {
            location.assign(url.href);
            return;
        }
        languageURL = url.href;
        languageTrigger = trigger;
        dialog.returnValue = 'stay';
        if (!dialog.open) dialog.showModal();
    });
    dialog.addEventListener('close', () => {
        if (dialog.returnValue === 'leave') {
            if (active) active.controller.abort();
            location.assign(languageURL);
        } else if (pendingSuccess) {
            location.assign(pendingSuccess);
        } else {
            languageTrigger?.focus();
        }
        pendingSuccess = null;
    });
    window.addEventListener('pagehide', () => {
        if (active) {
            const request = active;
            active = null;
            request.controller.abort();
            restore(request);
            status.textContent = status.dataset.retry;
        }
    });
    window.addEventListener('pageshow', () => {
        if (active) {
            active.controller.abort();
            restore(active);
            active = null;
            status.textContent = status.dataset.retry;
        }
        // Recount browser-restored values without registering duplicate listeners.
        const form = document.getElementById('review-form');
        init(form);
        form.querySelectorAll('[data-review-limit]').forEach(input => input.dispatchEvent(new Event('review:recount')));
    });
    init(document.getElementById('review-form'));
}(globalThis));
