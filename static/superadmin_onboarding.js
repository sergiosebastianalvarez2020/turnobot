(() => {
    const name = document.getElementById('business-name');
    const slug = document.getElementById('business-slug');
    if (!name || !slug || slug.readOnly) return;
    let edited = Boolean(slug.value);
    slug.addEventListener('input', () => { edited = Boolean(slug.value); });
    name.addEventListener('input', () => {
        if (edited) return;
        slug.value = name.value.normalize('NFD').replace(/[\u0300-\u036f]/g, '')
            .toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '');
    });
})();
