// Cancelled tournaments shown on their original date in the season timeline.
// They are kept apart from TOURNAMENTS so no count, filter total or heatmap
// ever treats them as active.
const CANCELLED_NOTICES = $CANCELLED_NOTICES_JSON$.map(function(t) {
  return Object.assign({ m: [], notice: true }, t);
});

function cancelledNoticesFrom(earliestDate) {
  return CANCELLED_NOTICES.filter(function(t) { return !earliestDate || !t.d || t.d >= earliestDate; });
}

function showCancelledCount(count) {
  var label = document.getElementById('cancelledCount');
  if (label) label.textContent = count ? ' + ' + count + (count === 1 ? ' avlyst' : ' avlyste') : '';
}

function cancelledNoticeHtml(t) {
  var di = formatDateInfo(t.d);
  var time = t.ts ? (t.te ? t.ts + '–' + t.te : t.ts) : '';
  var teams = tournamentTeams(t).map(function(team) { return escapeHtml(team.l); }).join(', ');
  return '<div class="tournament-card cancelled cancelled-notice">' +
    '<div class="cancelled-notice-title">AVLYST – spilles ikke</div>' +
    '<div class="tournament-card-header">' +
      '<div class="tournament-date"><div class="day">' + di.day + '</div><div class="month">' + di.month + '</div><div class="weekday">' + di.weekday + '</div>' +
        (time ? '<div class="time-range"><s>' + escapeHtml(time) + '</s></div>' : '') + '</div>' +
      '<div class="tournament-info"><h3><s>' + escapeHtml(t.h) + ' &middot; ' + escapeHtml(t.a) + '</s></h3>' +
        '<div class="tournament-meta"><span class="tag tag--age">' + escapeHtml(t.g) + '</span></div>' +
        (teams ? '<p class="cancelled-teams">Lag som skulle ha spilt: ' + teams + '</p>' : '') +
      '</div></div></div>';
}
