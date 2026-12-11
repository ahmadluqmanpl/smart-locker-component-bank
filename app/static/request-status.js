'use strict';

(() => {
    const panel = document.querySelector('[data-request-status-url]');
    if (!panel) return;

    const announcement = panel.querySelector('[data-request-announcement]');
    const stale = panel.querySelector('[data-request-stale]');
    let active = false;

    function showStale() {
        const message = 'Live updates are unavailable. The status shown may be out of date. Retrying automatically.';
        if (stale.textContent !== message) stale.textContent = message;
    }

    function updateRemaining() {
        const remaining = panel.querySelector('[data-request-expiry]');
        if (!remaining) return;
        const milliseconds = Date.parse(remaining.dateTime) - Date.now();
        if (!Number.isFinite(milliseconds)) return;
        const minutes = Math.max(0, Math.ceil(milliseconds / 60000));
        const hours = Math.floor(minutes / 60);
        remaining.textContent = minutes ? `${hours ? `${hours} h ` : ''}${minutes % 60} min remaining` : 'Pickup deadline passed';
        const instructions = panel.querySelector('[data-pickup-instructions]');
        if (instructions && minutes === 0) instructions.hidden = true;
    }

    async function refresh() {
        if (document.hidden || active) return;
        active = true;
        updateRemaining();
        try {
            const response = await fetch(panel.dataset.requestStatusUrl, {
                headers: {Accept: 'application/json'}, redirect: 'manual', signal: AbortSignal.timeout(8000),
            });
            if (!response.ok) return showStale();
            const {version} = await response.json();
            const current = panel.querySelector('[data-request-live]');
            if (!version) return showStale();
            if (version === current.dataset.version) {
                stale.textContent = '';
                return;
            }

            const fragment = await fetch(panel.dataset.requestFragmentUrl, {signal: AbortSignal.timeout(8000)});
            if (!fragment.ok || fragment.redirected) return showStale();
            const page = new DOMParser().parseFromString(await fragment.text(), 'text/html');
            const updated = page.querySelector('[data-request-live]');
            const badge = updated?.querySelector('.status');
            if (!updated?.dataset.version || !badge) return showStale();
            stale.textContent = '';
            if (updated.dataset.version === current.dataset.version) return;
            const previousBadge = current.querySelector('.status');
            const review = panel.querySelector('[data-request-review]');
            const restoreFocus = current.contains(document.activeElement) ||
                (badge.dataset.status !== 'PENDING_APPROVAL' && review?.contains(document.activeElement));
            current.replaceWith(updated);
            updateRemaining();
            if (badge.dataset.status !== 'PENDING_APPROVAL') review?.remove();
            if (restoreFocus) {
                const heading = updated.querySelector('h2');
                heading.tabIndex = -1;
                heading.focus();
            }
            announcement.textContent = badge.dataset.status !== previousBadge?.dataset.status
                ? `Request status: ${badge.textContent.trim()}.` : 'Request history updated.';
        } catch {
            showStale();
        } finally {
            active = false;
        }
    }

    setInterval(refresh, 10000);
    document.addEventListener('visibilitychange', refresh);
})();
