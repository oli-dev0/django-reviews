(function (root) {
    'use strict';

    function canDrift({ reduced, hidden, interacting }) {
        return !reduced && !hidden && !interacting;
    }
    if (typeof module !== 'undefined' && module.exports) {
        module.exports = { canDrift };
        return;
    }

    async function init(section) {
        const track = section.querySelector('.home-reviews__track');
        if (!track) return;
        if (document.fonts) await document.fonts.ready;
        const cards = Array.from(track.children);
        const motion = root.matchMedia('(prefers-reduced-motion: reduce)');
        let pointer = null;
        let pausedUntil = 0;
        let suppressClick = false;
        let previousTime = null;
        let position = track.scrollLeft;

        function layout() {
            cards.forEach(card => {
                const text = card.querySelector('.home-reviews__text');
                text.removeAttribute('data-overflow');
                const overflow = text.scrollHeight > parseFloat(getComputedStyle(text).lineHeight) * 3 + 1;
                text.toggleAttribute('data-overflow', overflow);
                card.querySelector('.home-reviews__more a').hidden = !overflow;
            });
        }

        function animate(time) {
            const elapsed = previousTime === null ? 0 : Math.min(time - previousTime, 50);
            previousTime = time;
            if (canDrift({
                reduced: motion.matches,
                hidden: document.hidden,
                interacting: pointer !== null || time < pausedUntil,
            }) && track.scrollWidth > track.clientWidth + 1) {
                // Recycle real cards at the left edge for a seamless rightward drift.
                if (position <= 0) {
                    const last = track.lastElementChild;
                    const step = last.getBoundingClientRect().width + parseFloat(getComputedStyle(track).columnGap);
                    track.prepend(last);
                    position += step;
                }
                position -= elapsed * 0.018;
                track.scrollLeft = position;
            } else {
                position = track.scrollLeft;
            }
            root.requestAnimationFrame(animate);
        }

        function pauseBriefly() {
            pausedUntil = root.performance.now() + 900;
            position = track.scrollLeft;
        }
        track.addEventListener('pointerdown', event => {
            if (!event.isPrimary || event.button !== 0) return;
            suppressClick = false;
            pointer = {
                id: event.pointerId,
                mouse: event.pointerType === 'mouse',
                x: event.clientX,
                left: track.scrollLeft,
                dragging: false,
            };
            pauseBriefly();
        });
        track.addEventListener('pointermove', event => {
            if (!pointer || event.pointerId !== pointer.id || !pointer.mouse) return;
            const distance = event.clientX - pointer.x;
            if (!pointer.dragging && Math.abs(distance) < 5) return;
            pointer.dragging = true;
            suppressClick = true;
            track.setPointerCapture(event.pointerId);
            track.classList.add('is-dragging');
            track.scrollLeft = pointer.left - distance;
            event.preventDefault();
            pauseBriefly();
        });
        function endDrag(event) {
            if (!pointer || (event.pointerId !== undefined && event.pointerId !== pointer.id)) return;
            const id = pointer.id;
            pointer = null;
            track.classList.remove('is-dragging');
            if (track.hasPointerCapture(id)) track.releasePointerCapture(id);
            pauseBriefly();
        }
        root.addEventListener('pointerup', endDrag);
        root.addEventListener('pointercancel', endDrag);
        root.addEventListener('blur', endDrag);
        track.addEventListener('lostpointercapture', endDrag);
        track.addEventListener('dragstart', event => event.preventDefault());
        track.addEventListener('click', event => {
            if (suppressClick && event.detail > 0) {
                event.preventDefault();
                event.stopPropagation();
                suppressClick = false;
            }
        }, true);
        track.addEventListener('wheel', pauseBriefly, { passive: true });
        track.addEventListener('keydown', pauseBriefly);
        track.addEventListener('scroll', () => {
            // Let touch/trackpad momentum finish before autoplay resumes.
            if (root.performance.now() < pausedUntil || Math.abs(track.scrollLeft - position) > 1) {
                pauseBriefly();
            }
        }, { passive: true });
        section.classList.add('home-reviews--enhanced');
        layout();
        if (root.ResizeObserver) new ResizeObserver(layout).observe(track);
        if (document.fonts) document.fonts.addEventListener('loadingdone', layout);
        root.requestAnimationFrame(animate);
    }
    document.querySelectorAll('[data-review-carousel]').forEach(init);
}(typeof window === 'undefined' ? globalThis : window));
