// Bell Tower's page behaviour. Everything works without it (plain forms and links);
// this makes checking a task off, saving a field or adding a task happen in place.
(function () {
  'use strict';

  // --- Forms marked data-live post in the background and the page's <main> is swapped
  // for the fresh one the server answers with. ---
  async function swap(response) {
    const here = location.pathname + location.search;
    const there = new URL(response.url);
    if (there.pathname + there.search !== here && !response.headers.get('X-Stay')) {
      location.href = response.url; return;
    }
    const doc = new DOMParser().parseFromString(await response.text(), 'text/html');
    const fresh = doc.getElementById('main');
    if (!fresh) { location.reload(); return; }
    const active = document.activeElement;
    const focusId = active && active.id;
    const keep = active && active.matches('[data-keep]') ? active.value : null;
    document.getElementById('main').replaceWith(fresh);
    const rail = doc.getElementById('rail');
    if (rail && document.getElementById('rail')) document.getElementById('rail').replaceWith(rail);
    if (focusId && document.getElementById(focusId)) {
      const el = document.getElementById(focusId);
      el.focus();
      if (keep !== null) el.value = keep;
    }
    document.dispatchEvent(new Event('bt:swap'));
  }

  async function submitLive(form, submitter) {
    const body = new FormData(form);
    if (submitter && submitter.name) body.append(submitter.name, submitter.value);
    form.setAttribute('aria-busy', 'true');
    try {
      const response = await fetch(form.action || location.href, {
        method: 'POST', body, headers: { 'X-Requested-With': 'fetch' }, credentials: 'same-origin',
      });
      if (!response.ok && response.status !== 400) {
        const text = response.status === 403 ? "You don't have permission to do that." : 'That didn’t work. Try again.';
        toast(text, true); return;
      }
      await swap(response);
    } catch (e) {
      form.removeAttribute('data-live'); form.submit();
    } finally { form.removeAttribute('aria-busy'); }
  }

  function toast(text, error) {
    let box = document.querySelector('.bt-toasts');
    if (!box) { box = document.createElement('div'); box.className = 'bt-toasts'; box.setAttribute('role', 'status'); document.getElementById('main').append(box); }
    const el = document.createElement('div');
    el.className = 'bt-toast' + (error ? ' error' : '');
    el.textContent = text; box.append(el);
  }

  document.addEventListener('submit', function (event) {
    const form = event.target;
    if (form.dataset.confirm && !window.confirm(form.dataset.confirm)) { event.preventDefault(); return; }
    if (!form.matches('form[data-live]')) return;
    event.preventDefault();
    submitLive(form, event.submitter);
  });

  // Fields marked data-autosubmit save as soon as they change.
  document.addEventListener('change', function (event) {
    const el = event.target;
    if (el.matches('[data-autosubmit]') && el.form) el.form.requestSubmit();
    if (el.matches('[data-show]')) {  // a control that reveals another block
      document.querySelectorAll(el.dataset.show).forEach(function (target) {
        target.hidden = el.type === 'checkbox' ? !el.checked : false;
      });
    }
    if (el.matches('[data-follow]')) showFollow();
  });

  // Enter in a one-line box that should submit (titles, comments).
  document.addEventListener('keydown', function (event) {
    const el = event.target;
    if (event.key === 'Enter' && !event.shiftKey && el.matches('textarea[data-enter]')) {
      event.preventDefault();
      if (el.matches('[data-autosubmit]')) el.blur(); else el.form.requestSubmit();
    }
    if (event.key === 'Escape') document.querySelectorAll('details.bt-menu[open]').forEach(function (d) { d.open = false; });
  });

  // --- Dialogs: <button data-open="id"> opens <dialog id>. ---
  document.addEventListener('click', function (event) {
    const opener = event.target.closest('[data-open]');
    if (opener) {
      const dialog = document.getElementById(opener.dataset.open);
      if (dialog) {
        for (const [key, value] of Object.entries(opener.dataset)) {
          if (!key.startsWith('set')) continue;  // data-set-project="3" fills [name=project]
          const field = dialog.querySelector('[name="' + key.slice(3).toLowerCase() + '"]');
          if (field) field.value = value;
        }
        dialog.showModal();
        const first = dialog.querySelector('[autofocus]');
        if (first) first.focus();
      }
      const menu = opener.closest('details'); if (menu) menu.open = false;
      return;
    }
    const closer = event.target.closest('[data-close]');
    if (closer) { closer.closest('dialog').close(); return; }
    if (event.target.matches('dialog.bt-dialog')) event.target.close();  // click on the backdrop
    const focus = event.target.closest('[data-focus]');
    if (focus) { const el = document.querySelector(focus.dataset.focus); if (el) { el.scrollIntoView({ block: 'center', behavior: 'smooth' }); el.focus(); } }
    document.querySelectorAll('details.bt-menu[open]').forEach(function (d) { if (!d.contains(event.target)) d.open = false; });
    const stepper = event.target.closest('.bt-stepper [data-step]');
    if (stepper) {
      const input = stepper.parentElement.querySelector('input');
      const next = Math.min(+input.max || 999, Math.max(+input.min || 0, (+input.value || 0) + +stepper.dataset.step));
      input.value = next;
      const out = stepper.parentElement.querySelector('output');
      if (out) out.textContent = next + (out.dataset.unit ? ' ' + out.dataset.unit + (next === 1 ? '' : 's') : '');
    }
    const dismiss = event.target.closest('[data-dismiss]');
    if (dismiss) dismiss.parentElement.remove();
    const copy = event.target.closest('[data-copy]');
    if (copy && navigator.clipboard) { navigator.clipboard.writeText(copy.dataset.copy); copy.textContent = 'Copied'; }
    const play = event.target.closest('[data-play]');
    if (play) playNotes(JSON.parse(play.dataset.play));
  });

  // --- Pairing code: six boxes that behave like one field. ---
  document.addEventListener('input', function (event) {
    const box = event.target;
    if (!box.matches('.bt-code input')) return;
    const boxes = Array.from(box.parentElement.querySelectorAll('input'));
    const digits = box.value.replace(/\D/g, '');
    if (digits.length > 1) {  // pasted
      boxes.forEach(function (b, i) { b.value = digits[i] || ''; });
      (boxes[Math.min(digits.length, boxes.length) - 1] || box).focus();
    } else {
      box.value = digits;
      if (digits && boxes[boxes.indexOf(box) + 1]) boxes[boxes.indexOf(box) + 1].focus();
    }
    box.form.querySelector('[name=code]').value = boxes.map(function (b) { return b.value; }).join('');
  });
  document.addEventListener('keydown', function (event) {
    const box = event.target;
    if (event.key === 'Backspace' && box.matches('.bt-code input') && !box.value) {
      const prev = box.previousElementSibling; if (prev) { prev.focus(); prev.value = ''; }
    }
  });

  // --- Pager settings: only the pickers for the chosen kind of thing to follow. ---
  function showFollow() {
    const picked = document.querySelector('[data-follow]:checked');
    if (!picked) return;
    document.querySelectorAll('[data-follow-for]').forEach(function (block) {
      block.hidden = block.dataset.followFor.split(' ').indexOf(picked.value) === -1;
    });
    const project = document.querySelector('[data-filter-lists]');
    if (project) filterByProject(project);
  }
  function filterByProject(select) {
    const want = select.value;
    document.querySelectorAll(select.dataset.filterLists).forEach(function (target) {
      let firstVisible = null;
      Array.from(target.options).forEach(function (option) {
        const ok = !option.dataset.project || option.dataset.project === want;
        option.hidden = option.disabled = !ok;
        if (ok && firstVisible === null) firstVisible = option;
      });
      if (target.selectedOptions[0] && target.selectedOptions[0].disabled && firstVisible) target.value = firstVisible.value;
    });
  }
  document.addEventListener('change', function (event) {
    if (event.target.matches('[data-filter-lists]')) filterByProject(event.target);
  });

  // --- Sounds: a jingle is [[frequency Hz, length ms], …]; 0 Hz is a rest. ---
  let audio = null;
  function playNotes(notes) {
    const AC = window.AudioContext || window.webkitAudioContext;
    if (!AC || !notes.length) return 0;
    if (audio) { try { audio.close(); } catch (e) { /* already closed */ } }
    audio = new AC();
    let at = audio.currentTime + 0.05;
    notes.forEach(function (note) {
      const seconds = note[1] / 1000;
      if (note[0] > 0) {
        const osc = audio.createOscillator(); const gain = audio.createGain();
        osc.type = 'square'; osc.frequency.value = note[0]; gain.gain.value = 0.05;
        osc.connect(gain); gain.connect(audio.destination);
        osc.start(at); osc.stop(at + seconds * 0.85);
      }
      at += seconds;
    });
    return at;
  }
  window.BellTower = { playNotes: playNotes, stopNotes: function () { if (audio) { try { audio.close(); } catch (e) { /* closed */ } audio = null; } } };

  // --- The clock in the rail. ---
  function tick() {
    document.querySelectorAll('[data-clock]').forEach(function (clock) {
      const zone = clock.dataset.zone || undefined;
      const now = new Date();
      try {
        clock.querySelector('.bt-time').textContent = now.toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit', timeZone: zone }).replace(/ ?[AP]M/, '');
        clock.querySelector('.bt-day').textContent = now.toLocaleDateString('en-US', { weekday: 'short', month: 'short', day: 'numeric', timeZone: zone });
      } catch (e) { /* unknown zone: keep what the server rendered */ }
    });
  }

  function ready() {
    showFollow(); tick();
    document.querySelectorAll('dialog[data-open-now]').forEach(function (d) { if (!d.open) d.showModal(); });
  }
  document.addEventListener('bt:swap', ready);
  document.addEventListener('DOMContentLoaded', ready);
  setInterval(tick, 20000);
})();

// Pager settings: the play button next to a jingle picker.
document.addEventListener('click', function (event) {
  const button = event.target.closest('[data-play-select]');
  if (!button) return;
  const option = button.parentElement.querySelector('select').selectedOptions[0];
  if (option && option.dataset.notes) window.BellTower.playNotes(JSON.parse(option.dataset.notes));
});
