/**
 * @file Static HTML markup for the Congress map page: top bar filters, map area,
 * rep card, AI chat panel, shared-bills card and demographic chart blocks.
 * initCongressMap.js attaches behaviour to the element ids defined here.
 */
export const CONGRESS_MAP_MARKUP = `<div class="top-bar">
  <div class="controls controls-filters">
    <div class="control-group control-group-term">
      <label for="congress-select">Term</label>
      <select id="congress-select" size="1"></select>
    </div>
    <div class="control-group control-group-chamber">
      <label for="chamber-select">Chamber</label>
      <select id="chamber-select" size="1">
        <option value="house">House</option>
        <option value="senate" selected>Senate</option>
      </select>
    </div>
    <div class="control-group control-group-party">
      <label for="state-party-tally-toggle">Party</label>
      <div class="state-party-tally" id="state-party-tally" hidden></div>
    </div>
    <div class="control-group control-group-view">
      <label for="view-select">View</label>
      <select id="view-select" size="1">
        <option value="members" selected>Members</option>
        <option value="bills">Bills</option>
      </select>
    </div>
  </div>
  <div class="controls controls-rank">
    <div class="control-group control-group-most-likes">
      <label for="most-likes-select">Top 20 Most Likes</label>
      <select id="most-likes-select" size="1">
        <option value="">Select representative</option>
      </select>
    </div>
    <div class="control-group control-group-most-dislikes">
      <label for="most-dislikes-select">Top 20 Most Dislikes</label>
      <select id="most-dislikes-select" size="1">
        <option value="">Select representative</option>
      </select>
    </div>
  </div>
</div>

<div id="map-layout">
  <div id="name-list">
    <div class="name-list-title" id="name-list-title">Representatives</div>
    <div id="name-list-items"></div>
  </div>
  <div id="map-card">
    <div class="zoom-out-hint">Double click to zoom out</div>
    <div id="spinner"><div class="spin-ring"></div></div>
    <div id="map"></div>
  </div>
</div>

<div class="map-bottom-bar">
  <div class="map-filter-bar" aria-label="Map filters">
    <button type="button" class="map-filter-btn map-filter-btn-action" id="party-chart-btn">Party</button>
    <button type="button" class="map-filter-btn map-filter-btn-action" id="age-chart-btn">Age</button>
    <button type="button" class="map-filter-btn" hidden>Net Worth</button>
    <button type="button" class="map-filter-btn map-filter-btn-action" id="gender-chart-btn">Gender</button>
  </div>
  <div class="rep-search" id="rep-search">
    <input
      class="rep-search-input"
      id="rep-search-input"
      type="search"
      placeholder="Search by name or bioguide ID..."
      autocomplete="off"
      aria-label="Search representatives by name or bioguide ID"
      aria-expanded="false"
      aria-controls="rep-search-results"
    />
    <ul class="rep-search-results" id="rep-search-results" role="listbox"></ul>
  </div>
</div>

<!-- Rep Card Section (inline, or popup overlay via .is-popup) -->
<div id="rep-section" role="dialog" aria-modal="false" aria-labelledby="rc-name">
  <div class="rep-card">
    <button type="button" class="rep-card-close" id="rep-card-close" aria-label="Close" hidden>
      <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M18.3 5.71a1 1 0 0 0-1.41 0L12 10.59 7.11 5.7A1 1 0 0 0 5.7 7.11L10.59 12 5.7 16.89a1 1 0 1 0 1.41 1.41L12 13.41l4.89 4.89a1 1 0 0 0 1.41-1.41L13.41 12l4.89-4.89a1 1 0 0 0 0-1.4z"/></svg>
    </button>

    <!-- TOP: Rep Info full width -->
    <div class="rep-left">
      <div class="rep-photo-wrap">
        <img class="rep-photo" id="rc-photo" src="" alt="Photo" onerror="this.src='https://via.placeholder.com/100?text=?'" />
        <a
          class="rep-bioguide-link"
          id="rc-bioguide"
          href="#"
          target="_blank"
          rel="noopener noreferrer"
        ></a>
      </div>
      <div class="rep-header-info">
        <div class="rep-name-row">
          <div class="rep-name" id="rc-name"></div>
          <div class="rep-vote-actions">
            <div class="rep-vote-item">
              <button type="button" class="rep-vote-btn" id="rep-vote-up" aria-label="Thumbs up">
                <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M1 21h4V9H1v12zm22-11c0-1.1-.9-2-2-2h-6.31l.95-4.57.03-.32c0-.41-.17-.79-.44-1.06L14.17 1 7.59 7.59C7.22 7.95 7 8.45 7 9v10c0 1.1.9 2 2 2h9c.83 0 1.54-.5 1.84-1.22l3.02-7.05c.09-.23.14-.47.14-.73v-2z"/></svg>
              </button>
              <span class="rep-vote-count" id="rep-vote-up-count">0</span>
            </div>
            <div class="rep-vote-item">
              <button type="button" class="rep-vote-btn" id="rep-vote-down" aria-label="Thumbs down">
                <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M15 3H6c-.83 0-1.54.5-1.84 1.22l-3.02 7.05c-.09.23-.14.47-.14.73v2c0 1.1.9 2 2 2h6.31l-.95 4.57-.03.32c0 .41.17.79.44 1.06L9.83 23l6.59-6.59c.36-.36.58-.86.58-1.41V5c0-1.1-.9-2-2-2zm4 0v12h4V3h-4z"/></svg>
              </button>
              <span class="rep-vote-count" id="rep-vote-down-count">0</span>
            </div>
          </div>
        </div>
        <div class="rep-details-grid" id="rc-details"></div>
      </div>
    </div>

    <!-- RIGHT: AI Chat -->
    <div class="rep-right">
      <div class="ai-chips" id="ai-chips"></div>
      <div class="ai-msgs" id="ai-msgs"></div>

      <div class="ai-row">
        <input class="ai-input" id="ai-input" type="text" placeholder="Ask anything about this representative..." />
        <button class="ai-btn" id="ai-btn">Ask →</button>
      </div>
    </div>

    <div id="rep-comments" class="rep-comments">
      <div class="rep-comments-header">
        <h3>Comments</h3>
        <span class="rep-comments-count" id="rep-comments-count">0 comments</span>
      </div>
      <div class="rep-comments-compose">
        <div class="rep-comments-compose-row">
          <img id="rep-comment-compose-avatar" class="rep-comment-avatar" src="" alt="" hidden>
          <textarea id="rep-comment-input" placeholder="Share your thoughts about this representative..."></textarea>
        </div>
        <button type="button" class="rep-comments-submit" id="rep-comment-submit">Post comment</button>
      </div>
      <div id="rep-comments-list"></div>
    </div>

  </div>
</div>

<div id="shared-bills-section">
  <div class="shared-bills-panel" id="shared-bills-panel">
    <div class="shared-bills-header">
      <h3 id="shared-bills-title">Both support these bills</h3>
    </div>
    <div class="shared-bills-wrap">
      <table class="shared-bills-table">
        <thead>
          <tr>
            <th class="shared-bills-sortable" data-sort="bill" scope="col" tabindex="0" role="columnheader" aria-sort="none">Bill</th>
            <th scope="col">Title</th>
            <th class="shared-bills-sortable" data-sort="sponsor" scope="col" tabindex="0" role="columnheader" aria-sort="none">Sponsor</th>
            <th class="shared-bills-sortable" data-sort="cosponsors" scope="col" tabindex="0" role="columnheader" aria-sort="none">Cosponsors</th>
            <th class="shared-bills-sortable" data-sort="introduced" scope="col" tabindex="0" role="columnheader" aria-sort="none">Introduced</th>
          </tr>
        </thead>
        <tbody id="shared-bills-body"></tbody>
      </table>
    </div>
  </div>
</div>

<div id="members-section">
  <div class="members-panel" id="rep-table-modal">
    <div class="rep-table-header">
      <div class="rep-table-title-nav">
        <button type="button" class="rep-table-nav-btn" id="rep-table-prev" aria-label="Previous congress term">←</button>
        <h3 id="rep-table-title">Representatives</h3>
        <button type="button" class="rep-table-nav-btn" id="rep-table-next" aria-label="Next congress term">→</button>
      </div>
      <div class="rep-table-header-end">
        <p class="rep-table-status" id="rep-table-status"></p>
      </div>
    </div>
    <div class="rep-table-wrap">
      <table class="rep-table">
        <thead>
          <tr>
            <th class="rep-table-sortable" data-sort="name" scope="col" tabindex="0" role="columnheader" aria-sort="none">Name</th>
            <th class="rep-table-sortable" data-sort="geo" id="rep-table-col-geo" scope="col" tabindex="0" role="columnheader" aria-sort="none">State</th>
            <th class="rep-table-sortable rep-table-party-col" data-sort="party" scope="col" tabindex="0" role="columnheader" aria-sort="none">Party</th>
            <th class="rep-table-sortable" data-sort="gender" scope="col" tabindex="0" role="columnheader" aria-sort="none">Gender</th>
            <th class="rep-table-sortable" data-sort="age" scope="col" tabindex="0" role="columnheader" aria-sort="none">Age</th>
            <th class="rep-table-sortable rep-table-networth-col" data-sort="networth" id="rep-table-col-networth" scope="col" tabindex="0" role="columnheader" aria-sort="none">Net Worth</th>
            <th class="rep-table-sortable rep-table-bills-col" data-sort="billsSponsored" id="rep-table-col-sponsored" scope="col" tabindex="0" role="columnheader" aria-sort="none">Sponsored</th>
            <th class="rep-table-sortable rep-table-bills-col" data-sort="billsCosponsored" id="rep-table-col-cosponsored" scope="col" tabindex="0" role="columnheader" aria-sort="none">Cosponsored</th>
          </tr>
          <tr class="rep-table-totals-row" id="rep-table-totals-row">
            <td></td>
            <td></td>
            <td id="rep-table-totals-party" class="rep-table-party-col">—</td>
            <td id="rep-table-totals-gender">—</td>
            <td id="rep-table-totals-age">—</td>
            <td id="rep-table-totals-networth" class="rep-table-networth-col"></td>
            <td id="rep-table-totals-sponsored" class="rep-table-bills-col"></td>
            <td id="rep-table-totals-cosponsored" class="rep-table-bills-col"></td>
          </tr>
        </thead>
        <tbody id="rep-table-body"></tbody>
      </table>
    </div>
  </div>
</div>

<div class="age-chart-overlay hidden" id="age-chart-overlay">
  <div class="age-chart-modal" id="age-chart-modal" role="dialog" aria-labelledby="age-chart-title">
    <div class="age-chart-header">
      <div class="age-chart-header-left">
        <label class="age-chart-chamber-label" for="age-chart-chamber">Chamber</label>
        <select id="age-chart-chamber" class="age-chart-chamber-select" aria-label="Chamber">
          <option value="house">House</option>
          <option value="senate">Senate</option>
        </select>
      </div>
      <div class="age-chart-title-block">
        <h3 id="age-chart-title">Average Age of Representatives</h3>
        <p class="age-chart-title-sub" id="age-chart-title-sub">(at the start of each term)</p>
      </div>
      <button type="button" class="age-chart-close" id="age-chart-close">Close</button>
    </div>
    <p class="age-chart-status" id="age-chart-status"></p>
    <div class="age-chart-wrap" id="age-chart-wrap">
      <div class="age-chart" id="age-chart"></div>
    </div>
    <div class="age-chart-resize-handle" id="age-chart-resize-handle" aria-hidden="true"></div>
  </div>
</div>

<div class="age-chart-overlay hidden" id="gender-chart-overlay">
  <div class="age-chart-modal" id="gender-chart-modal" role="dialog" aria-labelledby="gender-chart-title">
    <div class="age-chart-header">
      <div class="age-chart-header-left">
        <label class="age-chart-chamber-label" for="gender-chart-chamber">Chamber</label>
        <select id="gender-chart-chamber" class="age-chart-chamber-select" aria-label="Chamber">
          <option value="house">House</option>
          <option value="senate">Senate</option>
        </select>
      </div>
      <div class="age-chart-title-block">
        <h3 id="gender-chart-title">Gender of Representatives</h3>
        <div class="gender-chart-legend" aria-hidden="true">
          <span class="gender-chart-legend-item gender-chart-legend-male">Male</span>
          <span class="gender-chart-legend-item gender-chart-legend-female">Female</span>
        </div>
      </div>
      <button type="button" class="age-chart-close" id="gender-chart-close">Close</button>
    </div>
    <p class="age-chart-status" id="gender-chart-status"></p>
    <div class="age-chart-wrap" id="gender-chart-wrap">
      <div class="age-chart" id="gender-chart"></div>
    </div>
    <div class="age-chart-resize-handle" id="gender-chart-resize-handle" aria-hidden="true"></div>
  </div>
</div>

<div class="age-chart-overlay hidden" id="party-chart-overlay">
  <div class="age-chart-modal" id="party-chart-modal" role="dialog" aria-labelledby="party-chart-title">
    <div class="age-chart-header">
      <div class="age-chart-header-left">
        <label class="age-chart-chamber-label" for="party-chart-chamber">Chamber</label>
        <select id="party-chart-chamber" class="age-chart-chamber-select" aria-label="Chamber">
          <option value="house">House</option>
          <option value="senate">Senate</option>
        </select>
      </div>
      <div class="age-chart-title-block">
        <h3 id="party-chart-title">Party of Representatives</h3>
      </div>
      <button type="button" class="age-chart-close" id="party-chart-close">Close</button>
    </div>
    <p class="age-chart-status" id="party-chart-status"></p>
    <div class="age-chart-wrap" id="party-chart-wrap">
      <div class="age-chart" id="party-chart"></div>
    </div>
    <div class="age-chart-resize-handle" id="party-chart-resize-handle" aria-hidden="true"></div>
  </div>
</div>`;

/**
 * Put the map page markup into a container element.
 * @param {HTMLElement} root - Container to fill.
 */
export function renderCongressMapMarkup(root) {
  root.innerHTML = CONGRESS_MAP_MARKUP;
}
