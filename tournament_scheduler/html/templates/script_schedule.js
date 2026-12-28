// Schedule-only helpers and rendering
const MONTHS = ["jan","feb","mar","apr","mai","jun","jul","aug","sep","okt","nov","des"];
const MONTH_NAMES = ["januar","februar","mars","april","mai","juni","juli","august","september","oktober","november","desember"];
const WEEKDAY_NAMES = ["Søndag","Mandag","Tirsdag","Onsdag","Torsdag","Fredag","Lørdag"];

// The exporter serializes tournaments in canonical chronological order, but
// sort defensively so the timeline never depends on the JSON array order.
// ISO YYYY-MM-DD strings compare correctly across year boundaries.
function compareTournaments(a, b) {
  return (a.d || '').localeCompare(b.d || '') ||
    (a.ts || '').localeCompare(b.ts || '') ||
    (a.g || '').localeCompare(b.g || '') ||
    (a.a || '').localeCompare(b.a || '') ||
    (a.h || '').localeCompare(b.h || '') ||
    (a.id || '').localeCompare(b.id || '');
}
TOURNAMENTS.sort(compareTournaments);
// Keep the complete season stable while the upcoming-only view mutates the
// shared array consumed by the existing renderer and filter helpers.
const ALL_TOURNAMENTS = TOURNAMENTS.slice();

function localIsoDate() {
  var now = new Date();
  var y = String(now.getFullYear());
  var m = String(now.getMonth() + 1).padStart(2, '0');
  var d = String(now.getDate()).padStart(2, '0');
  return y + '-' + m + '-' + d;
}

function parseDate(s) {
  const [y, m, d] = s.split('-').map(Number);
  return new Date(y, m - 1, d);
}

function formatDateInfo(dateStr) {
  const d = parseDate(dateStr);
  return { full: WEEKDAY_NAMES[d.getDay()] + ' ' + d.getDate() + '. ' + MONTH_NAMES[d.getMonth()] };
}

function slotLabel(n) {
  const labels = ["Bane 1", "Bane 2", "Bane 3", "Bane 4"];
  return n >= 0 && n < labels.length ? labels[n] : 'Bane ' + (n + 1);
}

function tournamentTeams(t) {
  if (Array.isArray(t.p) && t.p.length) return t.p;
  const byLabel = {};
  (t.m || []).forEach(function(match) {
    [match[0], match[1]].forEach(function(label) {
      if (!byLabel[label]) byLabel[label] = { c: getClubFromTeam(label), l: label, g: t.g };
    });
  });
  return Object.values(byLabel);
}

function tournamentHasClub(t, club) {
  if (!club) return true;
  if (t.h === club) return true;
  return tournamentTeams(t).some(function(team) { return team.c === club; });
}

// The team names on a card, with the chosen club's own teams marked.
function teamListHtml(t, club) {
  return tournamentTeams(t).map(function(team) {
    var name = escapeHtml(team.l);
    return club && team.c === club ? '<strong>' + name + '</strong>' : name;
  }).join(', ') || 'ikke bestemt';
}

function toggleCard(card) {
  var open = card.classList.toggle('expanded');
  var button = card.querySelector('.tournament-toggle');
  if (!button) return;
  button.setAttribute('aria-expanded', String(open));
  button.textContent = open ? 'Skjul kampene' : 'Vis kampene';
}

// Populate filter selects
(function() {
  const arenaSel = document.getElementById('filterArena');
  const clubSel = document.getElementById('filterClub');
  if (!arenaSel || !clubSel) return;

  const arenas = [...new Set(TOURNAMENTS.concat(CANCELLED_NOTICES).map(t => t.a))].sort();
  const clubs = new Set();
  TOURNAMENTS.concat(CANCELLED_NOTICES).forEach(t => {
    if (t.h) clubs.add(t.h);
    tournamentTeams(t).forEach(function(team) { if (team.c) clubs.add(team.c); });
  });
  arenas.forEach(a => { const o = document.createElement('option'); o.value = a; o.textContent = a; arenaSel.appendChild(o); });
  [...clubs].sort().forEach(c => { const o = document.createElement('option'); o.value = c; o.textContent = c; clubSel.appendChild(o); });
})();

function buildMatchHTML(matches, byes) {
  const rounds = {};

  matches.forEach(([home, away, slot, roundNumber]) => {
    const roundKey = Number.isFinite(roundNumber) && roundNumber > 0 ? String(roundNumber) : '0';
    if (!rounds[roundKey]) rounds[roundKey] = { matches: [], byes: [] };
    rounds[roundKey].matches.push([home, away, slot]);
  });

  if (byes && Object.keys(byes).length) {
    for (const [roundNum, labels] of Object.entries(byes)) {
      const roundKey = String(parseInt(roundNum, 10) || 0);
      if (!rounds[roundKey]) rounds[roundKey] = { matches: [], byes: [] };
      for (const label of labels) {
        rounds[roundKey].byes.push(label);
      }
    }
  }

  const roundKeys = Object.keys(rounds).sort((a, b) => Number(a) - Number(b));
  if (!roundKeys.length) {
    return '<div class="match-grid"><div class="match-row"><span class="bye-label">Ingen kamper</span></div></div>';
  }

  return roundKeys.map((roundKey) => {
    const round = rounds[roundKey];
    const roundLabel = roundKey === '0' ? 'Uten runde' : 'Runde ' + roundKey;
    let html = '<section class="round-group">' +
      '<div class="round-group-header"><span>' + roundLabel + '</span><span class="round-group-count">' + round.matches.length + ' kamper</span></div>' +
      '<div class="match-grid">' +
      round.matches.map(([home, away, slot]) =>
        '<div class="match-row"><span>' + escapeHtml(home) + '</span><span class="vs">vs</span><span>' + escapeHtml(away) +
        '</span><span class="slot">' + slotLabel(slot) + '</span></div>'
      ).join('') +
      '</div>';

    if (round.byes.length) {
      html += '<div class="round-byes">' + round.byes.map((label) =>
        '<div class="match-row bye-row"><span class="bye-label">Pause</span><span class="vs">&middot;</span><span>' + escapeHtml(label) + '</span><span class="slot"></span></div>'
      ).join('') + '</div>';
    }

    html += '</section>';
    return html;
  }).join('');
}

function render() {
  var ageSel = document.getElementById('filterAge');
  var arenaSel = document.getElementById('filterArena');
  var clubSel = document.getElementById('filterClub');
  var searchSel = document.getElementById('filterSearch');
  var approvalSel = document.getElementById('filterApproval');
  var timeline = document.getElementById('timeline');
  var totalTournaments = document.getElementById('totalTournaments');
  var visibleCount = document.getElementById('visibleCount');
  var totalCount = document.getElementById('totalCount');
  var monthRange = document.getElementById('monthRange');

  var age = ageSel ? ageSel.value : '';
  var arena = arenaSel ? arenaSel.value : '';
  var club = clubSel ? clubSel.value : '';
  var search = searchSel ? searchSel.value.toLowerCase().trim() : '';
  var approval = approvalSel ? approvalSel.value : '';

  var html = '';
  var visible = 0;
  var cancelledShown = 0;

  var notices = cancelledNoticesFrom(upcomingFilter && upcomingFilter.checked ? localIsoDate() : '');
  var entries = TOURNAMENTS.concat(notices).sort(compareTournaments);
  for (var i = 0; i < entries.length; i++) {
    var t = entries[i];
    if (age && t.g !== age) continue;
    if (arena && t.a !== arena) continue;
    if (!tournamentHasClub(t, club)) continue;
    if (search) {
      var haystack = (t.a + ' ' + t.h + ' ' + t.g + ' ' + t.m.map(function(m) { return m[0] + ' ' + m[1]; }).concat(tournamentTeams(t).map(function(team) { return team.l; })).join(' ')).toLowerCase();
      if (haystack.indexOf(search) === -1) continue;
    }
    if (t.notice) {
      if (approval) continue;
      cancelledShown++;
      html += cancelledNoticeHtml(t);
      continue;
    }
    if (approval === 'approved' && t.ap !== 'approved') continue;
    if (approval === 'stale' && t.ap !== 'stale_approval') continue;
    if (approval === 'not_approved' && t.ap === 'approved') continue;

    visible++;
    if (!timeline) continue;

    // An unverified/manual placeholder or a movable candidate is not an
    // established hall/time booking, so it must not render like one.
    var manual = !!t.mb;
    var confirmationRequired = !!t.rhc;
    var di = formatDateInfo(t.d);
    var timeRangeHtml = '';
    if (manual) {
      timeRangeHtml = '<span class="time-range time-range--unconfirmed">Tid ikke bekreftet</span>';
    } else if (t.ts) {
      var timeLabel = t.te ? (t.ts + '–' + t.te) : t.ts;
      if (confirmationRequired) timeLabel += ' · krever bekreftelse';
      timeRangeHtml = '<span class="time-range">kl. ' + escapeHtml(timeLabel) + '</span>';
    }
    var arenaTag = escapeHtml(t.a || '');
    if (manual) {
      arenaTag = arenaTag ? arenaTag + ' (ikke bekreftet)' : 'Arena ikke bekreftet';
    } else if (confirmationRequired && arenaTag) {
      arenaTag += ' (krever bekreftelse)';
    }
    var cancelledClass = t.cx ? ' cancelled' : '';
    var manualClass = manual ? ' manual' : '';
    var cancelledBadge = t.cx
      ? '<div class="cancelled-badge"><svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>AVLYST' + (t.crp ? ': ' + escapeHtml(t.crp) : '') + '</div>'
      : '';
    var guestBadge = '';
    if (t.gs && (t.gs.o || t.gs.f)) {
      var guestParts = [];
      if (t.gs.o) guestParts.push(t.gs.o === 1 ? '1 ledig gjesteplass' : t.gs.o + ' ledige gjesteplasser');
      if (t.gs.f) guestParts.push(t.gs.f === 1 ? '1 gjesteplass fylt' : t.gs.f + ' gjesteplasser fylt');
      guestBadge = '<div class="guest-badge">' + guestParts.join(' \u00b7 ') + '</div>';
    }
    // Cancelled cards keep their cancellation presentation only; an active
    // tournament always gets exactly one public booking badge.
    var publicBooking = publicBookingStateOf(t);
    var bookingBadge = t.cx ? ''
      : '<div class="booking-badge booking-badge--' + publicBooking + '">' + publicBookingStateLabel(publicBooking) + '</div>';
    html += '<div class="tournament-card' + cancelledClass + manualClass + '" onclick="toggleCard(this)">' +
      '<div class="tournament-card-header">' +
        '<div class="tournament-info">' +
          cancelledBadge +
          '<p class="tournament-when"><span class="tournament-day">' + di.full + '</span>' + timeRangeHtml + '</p>' +
          '<h3>' + escapeHtml(t.g) + ' <span>&middot;</span> ' + arenaTag + '</h3>' +
          '<p class="tournament-host">Vertskap: ' + escapeHtml(t.h || 'ikke bestemt') + '</p>' +
          '<p class="tournament-teams">Lag: ' + teamListHtml(t, club) + '</p>' +
          '<div class="tournament-meta">' +
            (t.cx ? '<span class="tag tag--id">ID: ' + escapeHtml(t.id) + '</span>' : '') +
            bookingBadge +
            guestBadge +
            (t.tr ? '<span class="tag tag--travel">Lengst reise: ' + escapeHtml(t.tr) + '</span>' : '') +
          '</div></div>' +
      '</div>' +
      '<button type="button" class="tournament-toggle" aria-expanded="false">Vis kampene</button>' +
      '<div class="matches"><div class="matches-inner">' +
        '<div class="matches-header"><h4>Kamper per runde</h4><span class="count">' + t.m.length + ' stk</span></div>' +
        buildMatchHTML(t.m, t.b) +
      '</div></div></div>';
  }

  if (totalTournaments) totalTournaments.textContent = TOURNAMENTS.length;
  if (visibleCount) visibleCount.textContent = visible;
  showCancelledCount(cancelledShown);
  if (totalCount) totalCount.textContent = TOURNAMENTS.length;

  if (TOURNAMENTS.length && monthRange) {
    var first = parseDate(TOURNAMENTS[0].d);
    var last = parseDate(TOURNAMENTS[TOURNAMENTS.length - 1].d);
    monthRange.textContent = MONTHS[first.getMonth()] + ' ' + first.getFullYear() + ' \u2013 ' + MONTHS[last.getMonth()] + ' ' + last.getFullYear();
  }

  if (!timeline) return;
  timeline.innerHTML = html ||
    '<div class="no-results"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><circle cx="11" cy="11" r="8"/><line x1="21" y1="21" x2="16.65" y2="16.65"/></svg><p>Fant ingen turneringer. Trykk på «Vis alle turneringer» for å se alle.</p></div>';
}

var ageFilter = document.getElementById('filterAge');
var arenaFilter = document.getElementById('filterArena');
var clubFilter = document.getElementById('filterClub');
var searchFilter = document.getElementById('filterSearch');
var clearFilter = document.getElementById('filterClear');
var upcomingFilter = document.getElementById('filterUpcoming');
var clubDashboard = document.getElementById('clubDashboard');

// Remember club and age group on this device, so a returning visitor sees their own list.
// Storage can be blocked, for example in an embedded page; the filters then work as before.
var CHOICE_KEY = 'rvv-season-choice';
function saveChoice() {
  try {
    localStorage.setItem(CHOICE_KEY, JSON.stringify({ club: clubFilter.value, age: ageFilter.value }));
  } catch (error) { /* not remembered */ }
}
function restoreChoice() {
  if (!clubFilter || !ageFilter) return;
  try {
    var saved = JSON.parse(localStorage.getItem(CHOICE_KEY)) || {};
    [[clubFilter, saved.club], [ageFilter, saved.age]].forEach(function(pair) {
      // A club or age group that has left the season must not hide every tournament.
      var known = Array.from(pair[0].options).some(function(option) { return option.value === pair[1]; });
      if (known) pair[0].value = pair[1];
    });
  } catch (error) { /* nothing to restore */ }
  clubFilter.addEventListener('change', saveChoice);
  ageFilter.addEventListener('change', saveChoice);
  if (clearFilter) clearFilter.addEventListener('click', saveChoice);
}

function applyUpcomingFilter() {
  var source = upcomingFilter && upcomingFilter.checked
    ? ALL_TOURNAMENTS.filter(function(t) { return !t.d || t.d >= localIsoDate(); })
    : ALL_TOURNAMENTS;
  TOURNAMENTS.splice.apply(TOURNAMENTS, [0, TOURNAMENTS.length].concat(source));
  render();
}

if (upcomingFilter) upcomingFilter.addEventListener('change', applyUpcomingFilter);
if (ageFilter) ageFilter.addEventListener('change', render);
if (arenaFilter) arenaFilter.addEventListener('change', render);
var approvalFilter = document.getElementById('filterApproval');
if (approvalFilter) approvalFilter.addEventListener('change', render);
if (clubFilter) clubFilter.addEventListener('change', function() {
  var club = this.value;
  var dashboard = clubDashboard;
  if (club && dashboard && CLUB_STATS[club]) {
    var s = CLUB_STATS[club];
    document.getElementById('clubDashName').textContent = club;
    document.getElementById('clubDashHosted').textContent = s.hosted;
    document.getElementById('clubDashAway').textContent = s.away;
    document.getElementById('clubDashTravel').textContent = (s.travel_km || 0).toLocaleString();
    document.getElementById('clubDashTeams').textContent = s.teams;
    dashboard.style.display = 'block';
  } else if (dashboard) {
    dashboard.style.display = 'none';
  }
  render();
});
if (searchFilter) searchFilter.addEventListener('input', render);
if (clearFilter) clearFilter.addEventListener('click', function() {
  if (ageFilter) ageFilter.value = '';
  if (arenaFilter) arenaFilter.value = '';
  if (clubFilter) clubFilter.value = '';
  if (approvalFilter) approvalFilter.value = '';
  if (searchFilter) searchFilter.value = '';
  if (clubDashboard) clubDashboard.style.display = 'none';
  if (upcomingFilter) upcomingFilter.checked = true;
  applyUpcomingFilter();
});

restoreChoice();
applyUpcomingFilter();
