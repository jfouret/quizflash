// Card images are re-encoded in the browser: at most 1600 px and 1 MB, and the photo's
// EXIF data (GPS position) is dropped. SVG and GIF are sent as they are.
(function () {
  var MAX_SIDE = 1600;
  var MAX_BYTES = 1024 * 1024;

  function toBlob(canvas, type) {
    return new Promise(function (resolve) { canvas.toBlob(resolve, type, 0.85); });
  }

  async function shrink(input) {
    var file = input.files[0];
    if (!file || !/^image\/(png|jpeg|webp)$/.test(file.type)) return;
    var bitmap = await createImageBitmap(file);
    var ratio = Math.min(1, MAX_SIDE / Math.max(bitmap.width, bitmap.height));
    var canvas = document.createElement('canvas');
    canvas.width = Math.max(1, Math.round(bitmap.width * ratio));
    canvas.height = Math.max(1, Math.round(bitmap.height * ratio));
    var context = canvas.getContext('2d');
    context.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
    // A browser without WebP encoding answers with PNG, which may be too large.
    var blob = await toBlob(canvas, 'image/webp');
    if (blob.size > MAX_BYTES) {
      context.globalCompositeOperation = 'destination-over';
      context.fillStyle = '#fff';
      context.fillRect(0, 0, canvas.width, canvas.height);
      blob = await toBlob(canvas, 'image/jpeg');
    }
    var transfer = new DataTransfer();
    transfer.items.add(new File([blob], 'image', {type: blob.type}));
    input.files = transfer.files;
  }

  // Bound to the inputs, not the document: boosted navigation runs this file again.
  document.querySelectorAll('input[name="media_file"], input[name="target_file"]').forEach(function (input) {
    input.addEventListener('change', function () {
      var submit = input.form.querySelector('button[type="submit"]');
      submit.disabled = true;
      shrink(input)
        .catch(function () {}) // Sent as is; the server still validates it.
        .finally(function () { submit.disabled = false; });
    });
  });
})();

// Deck detail: fill the edit-card dialog from the card API, then submit the form.
(function () {
  var dialog = document.getElementById('edit-card');
  var form = document.getElementById('edit-card-form');
  if (!dialog || !form) return;

  var csrf = document.querySelector('meta[name="csrf-token"]');
  var fields = {
    question: document.getElementById('edit-question'),
    answer: document.getElementById('edit-answer'),
    details: document.getElementById('edit-details'),
    context: document.getElementById('edit-context'),
    expected: document.getElementById('edit-expected-time'),
    tags: document.getElementById('edit-tags'),
    choices: document.getElementById('edit-choices'),
    alt: document.getElementById('edit-media-alt'),
    targetClasses: document.getElementById('edit-target-classes'),
    targetAlt: document.getElementById('edit-target-alt'),
    showCount: document.getElementById('edit-show-count'),
    shuffle: document.getElementById('edit-shuffle'),
    teacherOff: document.getElementById('edit-teacher-off')
  };

  document.addEventListener('click', function (event) {
    var button = event.target.closest('[data-edit-card]');
    if (!button) return;
    var id = button.dataset.editCard;
    var headers = csrf ? {'X-CSRF-Token': csrf.content} : {};
    fetch('/api/cards/' + encodeURIComponent(id), {credentials: 'same-origin', headers: headers})
      .then(function (response) {
        if (!response.ok) throw new Error('card not found');
        return response.json();
      })
      .then(function (card) {
        // A choice card derives its answer: leave it empty so removing the choices asks for one.
        form.reset();
        fields.answer.value = card.choices.length ? '' : card.answer;
        fields.choices.value = card.choices.map(function (choice) {
          return (choice.correct ? '*' : '') + choice.text;
        }).join('\n');
        fields.alt.value = card.media_alt;
        fields.targetClasses.value = card.target_classes.join(' ');
        fields.targetAlt.value = card.target_alt;
        fields.showCount.checked = card.show_count;
        fields.shuffle.checked = card.shuffle;
        fields.teacherOff.checked = card.teacher_off;
        fields.question.value = card.question;
        fields.details.value = card.details;
        fields.context.value = card.context;
        fields.expected.value = card.expected_time_s || '';
        fields.tags.value = card.tags.map(function (tag) { return tag.name; }).join(', ');
        form.setAttribute('action', '/cards/' + encodeURIComponent(id) + '/update');
        dialog.showModal();
      })
      .catch(function () {
        window.alert('Could not load this card.');
      });
  });
})();
