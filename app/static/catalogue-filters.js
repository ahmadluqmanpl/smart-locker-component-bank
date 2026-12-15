'use strict';

// Catalogue filters: Category, Subcategory and "Available only" apply as soon as they change.
// The free-text search stays explicit (Filter button or Enter) so typing never reloads the page.
(() => {
    const form = document.querySelector('form.data-catalogue-filters');
    if (!form) return;

    function apply() {
        if (typeof form.requestSubmit === 'function') form.requestSubmit();
        else form.submit();
    }

    form.querySelectorAll('select, input[type="checkbox"]').forEach(control => {
        control.addEventListener('change', apply);
    });
})();
