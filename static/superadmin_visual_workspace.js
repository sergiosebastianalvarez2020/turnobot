document.querySelectorAll('[data-device]').forEach((button) => {
  button.addEventListener('click', () => {
    const frame = document.getElementById('preview-frame');
    if (!frame) return;
    frame.classList.toggle('mobile', button.dataset.device === 'mobile');
    document.querySelectorAll('[data-device]').forEach((item) => {
      item.setAttribute('aria-pressed', String(item === button));
    });
  });
});
