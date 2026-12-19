// The jingle editor: a 16-step grid, one note per step, previewed with WebAudio.
(function () {
  'use strict';
  const editor = document.getElementById('jingle-editor');
  if (!editor) return;
  const freqs = JSON.parse(editor.dataset.freqs);
  let steps = JSON.parse(editor.dataset.steps);
  let buzzer = 'passive';
  let timers = [];
  const field = editor.querySelector('[name=steps]');
  const bpmField = editor.querySelector('[name=bpm]');
  const grid = document.getElementById('jingle-grid');
  const playButton = document.getElementById('jingle-play');

  function stepMs() { return Math.round(60000 / (+bpmField.value || 132) / 4); }

  // Same shape the server sends a pager: rests merged, trailing silence dropped.
  function notes() {
    const last = steps.reduce(function (found, s, i) { return s >= 0 ? i : found; }, -1);
    const out = [];
    steps.slice(0, last + 1).forEach(function (s) {
      const freq = s >= 0 ? freqs[s] : 0;
      if (out.length && freq === 0 && out[out.length - 1][0] === 0) out[out.length - 1][1] += stepMs();
      else out.push([freq, stepMs()]);
    });
    return out;
  }

  function payload() {
    const n = notes();
    if (buzzer === 'active') return { type: 'beeps', pattern: n.map(function (x) { return x[0] ? x[1] : -x[1]; }) };
    return { type: 'tones', notes: n };
  }

  function draw() {
    grid.querySelectorAll('.bt-step').forEach(function (cell) {
      cell.setAttribute('aria-pressed', steps[+cell.dataset.step] === +cell.dataset.row ? 'true' : 'false');
    });
    field.value = JSON.stringify(steps);
    const n = notes();
    const seconds = n.reduce(function (sum, x) { return sum + x[1]; }, 0) / 1000;
    const count = steps.filter(function (s) { return s >= 0; }).length;
    document.getElementById('jingle-length').textContent = seconds.toFixed(2) + ' s · ' + count + (count === 1 ? ' note' : ' notes');
    document.getElementById('jingle-payload').textContent = JSON.stringify(payload());
  }

  function stop() {
    timers.forEach(clearTimeout); timers = [];
    window.BellTower.stopNotes();
    grid.querySelectorAll('.playing').forEach(function (c) { c.classList.remove('playing'); });
    playButton.lastChild.textContent = 'Play';
    playButton.dataset.playing = '';
  }

  function play() {
    stop();
    const n = buzzer === 'active' ? notes().map(function (x) { return [x[0] ? 2400 : 0, x[1]]; }) : notes();
    if (!n.length) return;
    window.BellTower.playNotes(n);
    playButton.lastChild.textContent = 'Stop';
    playButton.dataset.playing = '1';
    const total = n.reduce(function (sum, x) { return sum + x[1]; }, 0);
    for (let i = 0; i * stepMs() < total; i++) {
      timers.push(setTimeout(function () {
        grid.querySelectorAll('.playing').forEach(function (c) { c.classList.remove('playing'); });
        grid.querySelectorAll('[data-step="' + i + '"].bt-step').forEach(function (c) { c.classList.add('playing'); });
      }, 50 + i * stepMs()));
    }
    timers.push(setTimeout(stop, total + 120));
  }

  grid.addEventListener('click', function (event) {
    const cell = event.target.closest('.bt-step');
    if (!cell) return;
    const step = +cell.dataset.step, row = +cell.dataset.row;
    steps[step] = steps[step] === row ? -1 : row;
    draw();
    if (steps[step] >= 0) window.BellTower.playNotes([[buzzer === 'active' ? 2400 : freqs[row], stepMs()]]);
  });
  playButton.addEventListener('click', function () { if (playButton.dataset.playing) stop(); else play(); });
  document.getElementById('jingle-clear').addEventListener('click', function () { steps = steps.map(function () { return -1; }); stop(); draw(); });
  editor.querySelectorAll('[data-buzzer]').forEach(function (button) {
    button.addEventListener('click', function () {
      buzzer = button.dataset.buzzer;
      editor.querySelectorAll('[data-buzzer]').forEach(function (b) { b.setAttribute('aria-pressed', b === button ? 'true' : 'false'); });
      grid.classList.toggle('active', buzzer === 'active');
      draw();
    });
  });
  editor.querySelector('.bt-stepper').addEventListener('click', function () { setTimeout(draw, 0); });
  draw();
})();
