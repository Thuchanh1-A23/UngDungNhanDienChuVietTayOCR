
(function () {
  'use strict';
  const $ = s => document.querySelector(s);
  const msg = $('#msg'), btn = $('#loginBtn');
  let mode = 'login';

  function setMode(m) {
    if (btn.disabled) return;

    mode = m;
    const reg = m === 'register';
    $('#fullNameRow').hidden = !reg;
    $('#confirmRow').hidden = !reg;
    $('#subtitle').textContent = reg
      ? 'Tạo tài khoản mới'
      : 'Đăng nhập để sử dụng hệ thống';
    btn.textContent = reg ? 'Đăng ký' : 'Đăng nhập';
    $('#password').autocomplete = reg
      ? 'new-password'
      : 'current-password';

    const sl = $('#switchLogin'),
          sr = $('#switchRegister'),
          hint = $('#registerHint');

    if (sl) sl.hidden = reg;
    if (sr) sr.hidden = !reg;
    if (hint) hint.hidden = !reg;
    msg.hidden = true;
    $('#username').focus();
  }

  function goNext() {
    const next = new URLSearchParams(location.search).get('next');
    location.href = next && next.startsWith('/')
      && !next.startsWith('//')
      ? next : '/documents';
  }

  async function submit() {
    if (btn.disabled) return;

    const originalText = btn.textContent;

    msg.hidden = true;
    btn.disabled = true;
    btn.textContent = mode === 'register'
      ? 'Đang đăng ký...'
      : 'Đang đăng nhập...';

    btn.setAttribute('aria-busy', 'true');

    try {
      const reg = mode === 'register';

      const body = {
        username: $('#username').value.trim(),
        password: $('#password').value
      };
      if (!body.username || !body.password) {
        throw new Error(
          'Vui lòng nhập tên đăng nhập và mật khẩu.'
        );
      }

      if (reg) {
        body.confirm_password = $('#confirm').value;
        body.full_name = $('#fullName').value;

        if (body.password !== body.confirm_password) {
          throw new Error('Mật khẩu nhập lại không khớp.');
        }
      }

      const res = await fetch(
        reg ? '/api/register' : '/api/login',
        {
          method: 'POST',
          credentials: 'same-origin',
          headers: {
            'Content-Type': 'application/json'
          },
          body: JSON.stringify(body)
        }
      );

      const data = await res.json().catch(() => ({}));

      if (!res.ok || !data.success) {
        throw new Error(
          data.message || (
            reg ? 'Không đăng ký được.'
                : 'Không đăng nhập được.'
          )
        );
      }

      goNext();

    } catch (e) {
      msg.textContent = e.message;
      msg.hidden = false;
      btn.disabled = false;
      btn.textContent = originalText;
      btn.removeAttribute('aria-busy');
    }
  }

  btn.addEventListener('click', submit);

  ['username', 'password', 'confirm', 'fullName']
    .forEach(id => {
      $('#' + id).addEventListener('keydown', e => {
        if (e.key === 'Enter') submit();
      });
    });

  const toReg = $('#toRegister'),
        toLog = $('#toLogin');

  if (toReg) {
    toReg.addEventListener('click', e => {
      e.preventDefault();
      setMode('register');
    });
  }

  if (toLog) {
    toLog.addEventListener('click', e => {
      e.preventDefault();
      setMode('login');
    });
  }

  if (
    new URLSearchParams(location.search).get('mode')
    === 'register' && toReg
  ) {
    setMode('register');
  }
})();
