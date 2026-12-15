'use strict';
document.documentElement.classList.add('js');
document.querySelectorAll('.institution-logos img').forEach(image=>image.addEventListener('error',()=>{image.parentElement.textContent=image.alt;}));
const csrfToken = document.querySelector('meta[name="csrf-token"]').content;
let toastTimer;
function toast(message) { const node=document.querySelector('#toast'); node.textContent=message; node.classList.add('visible'); clearTimeout(toastTimer); toastTimer=setTimeout(()=>node.classList.remove('visible'),3000); }
const themeToggle = document.querySelector('#theme-toggle');
const prefersDark = matchMedia('(prefers-color-scheme: dark)');
const currentTheme = () => document.documentElement.dataset.theme || (prefersDark.matches ? 'dark' : 'light');
function updateThemeControl() {
    const dark = currentTheme() === 'dark';
    themeToggle.setAttribute('aria-pressed', String(dark));
    themeToggle.title = dark ? 'Switch to light theme' : 'Switch to dark theme';
}
updateThemeControl();
themeToggle.hidden = false;
prefersDark.addEventListener('change', updateThemeControl);
themeToggle.addEventListener('click', () => {
    const theme = currentTheme() === 'dark' ? 'light' : 'dark';
    document.documentElement.dataset.theme = theme;
    try { localStorage.setItem('theme', theme); } catch {}
    updateThemeControl();
});
const menu = document.querySelector('#navigation');
const trigger = document.querySelector('[data-open="navigation"]');
if (menu && trigger) {
    const compactNav = matchMedia('(width < 75em)');
    // The icon inside the trigger fires a click of its own, so descendant nodes
    // count as "inside": otherwise the document handler closes the menu that the
    // trigger handler just opened.
    const inDisclosure = node => node && (trigger === node || trigger.contains(node) || menu.contains(node));
    const expanded = () => compactNav.matches && !menu.hidden;
    function setMenu(open) {
        menu.hidden = compactNav.matches && !open;
        trigger.setAttribute('aria-expanded', String(compactNav.matches && open));
        trigger.setAttribute('aria-label', open ? 'Close menu' : 'Open menu');
    }
    function syncNavigation() {
        const active = document.activeElement;
        if (compactNav.matches) {
            trigger.hidden = false;
            if (menu.contains(active)) trigger.focus();
            setMenu(false);
        } else {
            setMenu(false);
            if (active === trigger) (menu.querySelector('[aria-current="page"]') || menu.querySelector('a'))?.focus();
            trigger.hidden = true;
        }
    }
    trigger.addEventListener('click', () => setMenu(!expanded()));
    compactNav.addEventListener('change', syncNavigation);
    document.addEventListener('keydown', event => {
        if (event.key === 'Escape' && expanded()) {
            event.preventDefault();
            trigger.focus();
            setMenu(false);
        }
    });
    document.addEventListener('focusin', event => {
        if (expanded() && !inDisclosure(event.target)) setMenu(false);
    });
    document.addEventListener('click', event => {
        if (expanded() && !inDisclosure(event.target)) {
            if (menu.contains(document.activeElement)) trigger.focus();
            setMenu(false);
        }
    });
    document.documentElement.classList.add('mobile-nav-ready');
    syncNavigation();
}
document.querySelector('[data-error-summary]')?.focus();
document.querySelectorAll('[data-error-summary] a[href^="#"]').forEach(link => {
    link.addEventListener('click', event => {
        const field = document.getElementById(link.hash.slice(1));
        if (!field) return;
        event.preventDefault();
        field.focus();
    });
});

// Keep native rules and localized messages; collect the invalid events from a submit into one summary.
let validationId = 0;
const nativeErrors = new WeakMap();
document.addEventListener('invalid', event => {
    const field = event.target;
    if (!field.form || nativeErrors.has(field.form)) return;
    const form = field.form;
    nativeErrors.set(form, true);
    requestAnimationFrame(() => {
        nativeErrors.delete(form);
        if (!form.isConnected) return;
        const fields = [...form.elements].filter(control => control.willValidate && !control.validity.valid);
        if (!fields.length) return;
        let summary = form.querySelector('[data-native-error-summary]');
        if (!summary) {
            summary = document.createElement('div');
            summary.className = 'error-summary';
            summary.dataset.nativeErrorSummary = '';
            summary.tabIndex = -1;
            summary.setAttribute('role', 'alert');
            form.prepend(summary);
        }
        const heading = document.createElement('h2');
        heading.textContent = 'Check the highlighted fields';
        const list = document.createElement('ul');
        summary.replaceChildren(heading, list);
        for (const control of fields) {
            if (!control.id) control.id = `validation-field-${++validationId}`;
            const errorId = `${control.id}-native-error`;
            let inline = document.getElementById(errorId);
            if (!inline) {
                inline = document.createElement('p');
                inline.id = errorId;
                inline.className = 'field-error';
                const anchor = control.closest('.stepper') || control.closest('label') || control;
                anchor.after(inline);
                const previousInvalid = control.getAttribute('aria-invalid');
                const clear = () => {
                    if (!control.validity.valid) return;
                    inline.remove();
                    summary.querySelector(`[data-error-for="${CSS.escape(control.id)}"]`)?.remove();
                    const descriptions = (control.getAttribute('aria-describedby') || '').split(/\s+/).filter(id => id && id !== errorId);
                    if (descriptions.length) control.setAttribute('aria-describedby', descriptions.join(' '));
                    else control.removeAttribute('aria-describedby');
                    if (previousInvalid === null) control.removeAttribute('aria-invalid');
                    else control.setAttribute('aria-invalid', previousInvalid);
                    if (!summary.querySelector('li')) summary.remove();
                    control.removeEventListener('input', clear);
                    control.removeEventListener('change', clear);
                };
                control.addEventListener('input', clear);
                control.addEventListener('change', clear);
            }
            inline.textContent = control.validationMessage;
            const descriptions = new Set((control.getAttribute('aria-describedby') || '').split(/\s+/).filter(Boolean));
            descriptions.add(errorId);
            control.setAttribute('aria-describedby', [...descriptions].join(' '));
            control.setAttribute('aria-invalid', 'true');
            const entry = document.createElement('li');
            entry.dataset.errorFor = control.id;
            const link = document.createElement('a');
            link.href = `#${control.id}`;
            const label = control.getAttribute('aria-label') || control.labels?.[0]?.textContent.trim() || control.name || 'Field';
            link.textContent = `${label}: ${control.validationMessage}`;
            link.addEventListener('click', event => { event.preventDefault(); control.focus(); });
            entry.append(link);
            list.append(entry);
        }
        summary.focus();
    });
}, true);

document.querySelectorAll('[data-step]').forEach(button => {
    button.addEventListener('click', () => {
        const input = button.parentElement.querySelector('input');
        input.value = Math.max(Number(input.min), Math.min(Number(input.max), Number(input.value) + Number(button.dataset.step)));
        input.dispatchEvent(new Event('change', {bubbles: true}));
    });
    button.hidden = false;
});
async function cartRequest(id,method='GET',quantity){const response=await fetch('/student/cart/items'+(id===undefined?'':'/'+id),{method,headers:{'Content-Type':'application/json','X-CSRFToken':csrfToken},...(method==='GET'?{}:{body:JSON.stringify({quantity})})});let data;try{data=await response.json();}catch{throw new Error('Please refresh the page and try again.');}if(!response.ok)throw new Error(data.error||'Could not update cart');return data;}
const maxCartQuantity = 100000;
let cartSaving = false;
const cartStatus = document.querySelector('#cart-save-status');
const checkoutForm = document.querySelector('.checkout-summary');
function syncCart(data) {
    document.querySelectorAll('[data-cart-count]').forEach(node => node.textContent = data.count);
    const headerCount = document.querySelector('[data-header-cart-count]');
    if (headerCount) {
        headerCount.textContent = data.count > 99 ? '99+' : data.count;
        headerCount.closest('a').setAttribute('aria-label', `Cart, ${data.count} ${data.count === 1 ? 'item' : 'items'}`);
    }
    document.querySelectorAll('[data-line-count]').forEach(node => node.textContent = data.items.length);
    document.querySelectorAll('[data-in-cart]').forEach(node => {
        const quantity = data.items.find(item => item.id === Number(node.dataset.inCart))?.quantity || 0;
        node.hidden = !quantity;
        node.textContent = 'In Cart: ' + quantity;
    });
    document.querySelectorAll('[data-add]').forEach(form => {
        const item = data.items.find(entry => entry.id === Number(form.dataset.add));
        const input = form.elements.quantity;
        const remaining = Math.max(0, Math.min(item?.available ?? Number(form.dataset.available), maxCartQuantity) - (item?.quantity ?? 0));
        input.max = remaining;
        if (!remaining) input.value = 0;
        else if (Number(input.value) > remaining) input.value = remaining;
        else if (input.value === '0') input.value = 1;
        form.querySelectorAll('.stepper button, button[type="submit"], input[type="number"]').forEach(control => control.disabled = !remaining);
    });
    document.querySelectorAll('[data-cart-line]').forEach(row => {
        const item = data.items.find(item => item.id === Number(row.dataset.cartLine));
        if (!item) { row.remove(); return; }
        const update = row.querySelector('[data-cart-update]');
        const input = update.elements.quantity;
        input.value = input.defaultValue = item.quantity;
        input.max = Math.min(item.available, maxCartQuantity);
        update.hidden = !item.available;
        const warning = row.querySelector('[data-cart-warning]');
        warning.textContent = item.warning;
        warning.hidden = !item.warning;
        row.dataset.unavailable = String(Boolean(item.warning));
        row.querySelector('[data-available]').textContent = `${item.available} available`;
        const saved = row.querySelector('[data-saved-quantity]');
        saved.textContent = `${item.quantity} in cart`;
        saved.hidden = Boolean(item.available);
    });
    const empty = document.querySelector('#empty-cart');
    if (empty) empty.hidden = data.items.length > 0;
}
function updateCheckout() {
    if (!checkoutForm) return;
    checkoutForm.querySelector('[data-blocker="empty"]').hidden = Boolean(document.querySelector('[data-cart-line]'));
    checkoutForm.querySelector('[data-blocker="unavailable"]').hidden = !document.querySelector('[data-unavailable="true"]');
    checkoutForm.querySelector('[data-blocker="saving"]').hidden = !cartSaving;
    checkoutForm.querySelector('button[type="submit"]').disabled = checkoutForm.dataset.submitting === 'true' || Boolean(checkoutForm.querySelector('[data-blocker]:not([hidden])'));
}
checkoutForm?.addEventListener('submit', event => {
    if (event.defaultPrevented || cartSaving || checkoutForm.dataset.submitting === 'true' || checkoutForm.querySelector('[data-blocker]:not([hidden])')) {
        event.preventDefault();
        return;
    }
    checkoutForm.dataset.submitting = 'true';
    const status = checkoutForm.querySelector('[data-checkout-status]');
    status.hidden = false;
    status.textContent = 'Submitting request…';
    updateCheckout();
});
if (checkoutForm) window.addEventListener('pageshow', () => {
    delete checkoutForm.dataset.submitting;
    const status = checkoutForm.querySelector('[data-checkout-status]');
    status.hidden = true;
    status.textContent = '';
    updateCheckout();
});
async function updateCartLine(form, remove = false) {
    if (cartSaving) return;
    const row = form.closest('[data-cart-line]');
    const input = row.querySelector('[data-cart-update]').elements.quantity;
    const error = row.querySelector('.row-error');
    error.textContent = '';
    if (!remove && !input.validity.valid) {
        const message = input.validationMessage;
        input.value = input.defaultValue;
        error.textContent = message;
        return;
    }
    if (!remove && input.value === input.defaultValue) return;
    const controls = [...document.querySelectorAll('[data-cart-line] button:not(:disabled), [data-cart-line] input[type="number"]:not(:disabled)')];
    const active = controls.includes(document.activeElement) ? document.activeElement : null;
    const quantity = Number(input.value);
    cartSaving = true;
    updateCheckout();
    cartStatus.hidden = false;
    cartStatus.textContent = 'Saving cart…';
    controls.forEach(node => node.disabled = true);
    try {
        syncCart(await cartRequest(row.dataset.cartLine, remove ? 'DELETE' : 'PATCH', quantity));
        cartStatus.textContent = remove ? 'Item removed. Cart saved.' : 'Cart saved.';
    } catch (exc) {
        input.value = input.defaultValue;
        cartStatus.textContent = 'Cart not saved.';
        error.textContent = exc.message;
    } finally {
        controls.forEach(node => node.disabled = false);
        cartSaving = false;
        updateCheckout();
        if (active && document.activeElement === document.body) {
            if (active.isConnected && !active.closest('[hidden]')) active.focus();
            else document.querySelector('#continue-browsing')?.focus();
        }
    }
}
document.querySelectorAll('[data-cart-update]').forEach(form => {
    form.addEventListener('submit', event => { event.preventDefault(); updateCartLine(form); });
    form.elements.quantity.addEventListener('change', () => updateCartLine(form));
});
document.querySelectorAll('[data-cart-remove]').forEach(form => form.addEventListener('submit', event => {
    event.preventDefault();
    updateCartLine(form, true);
}));
const accountSearch = document.querySelector('#account-search');
accountSearch?.addEventListener('input', () => {
  const rawQuery = accountSearch.value.trim();
  document.querySelectorAll('[data-account-query]').forEach(input => input.value = rawQuery);
  const query = rawQuery.toLowerCase();
  const rows = document.querySelectorAll('[data-account]');
  let matches = 0;
  for (const row of rows) {
    row.hidden = !row.dataset.account.toLowerCase().includes(query);
    if (!row.hidden) matches++;
  }
  document.querySelector('#accounts-empty').hidden = matches > 0;
});
function activeNavigation(){
  const current = new URL(location.href);
  document.querySelectorAll('#navigation a').forEach(link => {
    const target = new URL(link.href);
    let active = target.pathname === current.pathname;
    if (active && target.pathname === '/staff') {
      active = target.searchParams.get('tab') === (current.searchParams.get('tab') || 'packing');
    } else if (target.pathname !== '/staff/accounts') {
      active = active && target.search === current.search && target.hash === current.hash;
    }
    if (active) link.setAttribute('aria-current','page'); else link.removeAttribute('aria-current');
  });
}
activeNavigation();window.addEventListener('hashchange',activeNavigation);
let catalogueSaving = false;
document.querySelectorAll('[data-add]').forEach(form => form.addEventListener('submit', async event => {
    event.preventDefault();
    if (catalogueSaving || !form.reportValidity() || form.elements.quantity.disabled) return;
    catalogueSaving = true;
    const buttons = document.querySelectorAll('[data-add] button:not([type=button]):enabled');
    const errorNode = form.querySelector('.row-error');
    errorNode.textContent = '';
    buttons.forEach(button => button.disabled = true);
    try {
        syncCart(await cartRequest(form.dataset.add, 'POST', Number(form.elements.quantity.value)));
        toast('Added to cart');
    } catch (error) {
        errorNode.textContent = error.message;
    } finally {
        buttons.forEach(button => button.disabled = button.form.elements.quantity.disabled);
        catalogueSaving = false;
    }
}));

document.addEventListener('submit', event => {
    const confirmation = event.target.dataset.confirm;
    if (confirmation && !window.confirm(confirmation)) event.preventDefault();
});

const lockerGrid = document.querySelector('[data-lockers-url]');
if (lockerGrid) {
    let refreshing = false;
    let stale = false;
    const status = lockerGrid.querySelector('[data-esp32-status]');
    const pollError = lockerGrid.querySelector('[data-locker-poll-error]');
    const recoveryMessage = lockerGrid.querySelector('[data-locker-recovery-message]');
    const reloadLink = lockerGrid.querySelector('[data-locker-reload]');
    const recoverySelector = '[data-locker-recovery-form]';
    let recoveryLocked = false;
    const cards = [...lockerGrid.querySelectorAll('[data-locker-code]')];
    const actionSelectors = {
        reset_url: '[data-bay-reset]',
        clear_url: '[data-bay-clear]',
        controller_clear_url: '[data-controller-clear]',
    };
    const actions = Object.entries(actionSelectors);
    const actionForms = Object.values(actionSelectors).join(', ');
    // Portal commands (Open bay / tare / calibrate) are rendered hidden unless the
    // bay was command-ready at page load; polling must keep their visibility current.
    const commandSelectors = ['[data-command-open]', '[data-command-tare]', '[data-command-calibrate]'];
    const guardedForms = actionForms + ', ' + commandSelectors.join(', ');
    const isActionUrl = url => url === null || (typeof url === 'string' && /^\/(?![/\\])/.test(url));
    const isLockerSnapshot = locker => locker &&
        ['state', 'state_label', 'door_label', 'lock_label'].every(key => typeof locker[key] === 'string') &&
        ['commissioned', 'inspection_fault', 'weight_warning', 'controller_clear_pending', 'command_ready', 'command_pending'].every(key => typeof locker[key] === 'boolean') &&
        actions.every(([key]) => isActionUrl(locker[key]));
    const showStale = () => {
        stale = true;
        const message = 'Live refresh failed. Locker status may be out of date. Bay actions are paused until live updates resume. Retrying automatically.';
        if (pollError.textContent !== message) pollError.textContent = message;
        const focusedButton = document.activeElement?.closest('button');
        const focusedForm = focusedButton?.form ?? null;
        lockerGrid.querySelectorAll(guardedForms).forEach(form => form.querySelector('button').disabled = true);
        if (lockerGrid.contains(focusedForm) && focusedForm.matches(guardedForms)) focusedForm.closest('[data-locker-code]').focus();
        if (reloadLink && !recoveryLocked) {
            // Polling does not return recovery assignments or allowed recovery actions.
            recoveryLocked = true;
            lockerGrid.querySelectorAll(recoverySelector).forEach(form => form.querySelector('button').disabled = true);
            recoveryMessage.textContent = 'Recovery actions are paused. Reload the lockers page to check current assignments and door status before continuing.';
            reloadLink.hidden = false;
            if (lockerGrid.contains(focusedForm) && focusedForm.matches(recoverySelector)) reloadLink.focus();
        }
    };
    const updateForm = (form, url) => {
        const restoreFocus = form.contains(document.activeElement) && (!url || url !== form.getAttribute('action'));
        form.hidden = !url;
        form.querySelector('button').disabled = !url;
        if (url) form.setAttribute('action', url);
        else form.removeAttribute('action');
        if (restoreFocus) form.closest('[data-locker-code]').focus();
    };
    const refresh = async () => {
        if (document.hidden || refreshing) return;
        refreshing = true;
        try {
            const response = await fetch(lockerGrid.dataset.lockersUrl, {
                cache: 'no-store', headers: {Accept: 'application/json'}, redirect: 'manual', signal: AbortSignal.timeout(8000),
            });
            if (!response.ok || response.redirected) return showStale();
            const {device, lockers} = await response.json();
            if (typeof device?.status !== 'string' || typeof device.last_seen !== 'string' || typeof device.online !== 'boolean' ||
                !['fault', 'halted'].every(key => device[key] === null || typeof device[key] === 'boolean') || !Array.isArray(lockers)) return showStale();
            const updates = cards.map(card => lockers.find(entry => entry?.code === card.dataset.lockerCode));
            if (!updates.every(isLockerSnapshot)) return showStale();

            const label = `ESP32 ${device.status}`;
            if (status.textContent !== label) status.textContent = label;
            status.classList.toggle('success', device.online);
            status.classList.toggle('muted', !device.online);
            lockerGrid.querySelector('[data-esp32-seen]').textContent = device.last_seen;
            lockerGrid.querySelector('[data-esp32-fault]').hidden = !device.fault;
            lockerGrid.querySelector('[data-esp32-halted]').hidden = !device.halted;
            cards.forEach((card, index) => {
                const locker = updates[index];
                card.querySelector('[data-locker-state]').textContent = locker.state_label;
                card.querySelector('[data-locker-uncommissioned]').hidden = locker.commissioned || locker.state === 'AVAILABLE';
                card.querySelector('[data-locker-door]').textContent = locker.door_label;
                card.querySelector('[data-locker-lock]').textContent = locker.lock_label;
                card.querySelector('[data-locker-session]').textContent = locker.session_label;
                card.querySelector('[data-locker-inspection]').hidden = !locker.inspection_fault;
                card.querySelector('[data-locker-weight-warning]').hidden = !locker.weight_warning;
                for (const [key, selector] of actions) updateForm(card.querySelector(selector), locker[key]);
                for (const selector of commandSelectors) {
                    const form = card.querySelector(selector);
                    if (!form) continue;
                    form.hidden = !locker.command_ready;
                    const button = form.querySelector('button');
                    if (button) button.disabled = !locker.command_ready || locker.command_pending;
                }
                card.querySelector('[data-controller-clear-pending]').hidden = !locker.controller_clear_pending;
                card.querySelector('[data-command-pending]').hidden = !locker.command_pending;
            });
            stale = false;
            pollError.textContent = '';
        } catch {
            showStale();
        } finally {
            refreshing = false;
        }
    };
    lockerGrid.addEventListener('submit', event => {
        if ((event.target.matches(guardedForms) && (stale || event.target.hidden)) ||
            (recoveryLocked && event.target.matches(recoverySelector))) {
            event.preventDefault();
            event.stopPropagation();
        }
    });
    lockerGrid.querySelector('[data-locker-refresh]').addEventListener('click', event => {
        event.preventDefault();
        refresh();
    });
    setInterval(refresh, 5000);
    document.addEventListener('visibilitychange', refresh);
}

// Keep the packing queue current without a manual refresh. The whole page is
// fetched and only this region is swapped, so focus and scroll stay intact.
const packingRegion = document.querySelector('[data-packing-region]');
if (packingRegion) setInterval(async () => {
    if (document.hidden || packingRegion.contains(document.activeElement)) return;
    try {
        const response = await fetch(location.pathname + '?tab=packing', {cache: 'no-store'});
        if (!response.ok) return;
        const doc = new DOMParser().parseFromString(await response.text(), 'text/html');
        const fresh = doc.querySelector('[data-packing-region]');
        if (fresh && fresh.innerHTML !== packingRegion.innerHTML) packingRegion.innerHTML = fresh.innerHTML;
        const freshCount = doc.querySelector('.staff-metrics a[href="?tab=packing"] strong');
        const shownCount = document.querySelector('.staff-metrics a[href="?tab=packing"] strong');
        if (freshCount && shownCount) shownCount.textContent = freshCount.textContent;
    } catch {}
}, 5000);

const pendingBadge = document.querySelector('[data-count-url]');
if (pendingBadge) setInterval(async () => {
    if (document.hidden) return;
    try {
        const response = await fetch(pendingBadge.dataset.countUrl);
        if (response.ok) pendingBadge.textContent = (await response.json()).count;
    } catch { /* Keep the last known count when offline. */ }
}, 10000);
