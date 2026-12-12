# Frontend: Congress map with co-sponsorship graph and AI chat (Aditi Reddy Doma)

These are the map and chatbot files from the iCitizen React app, taken from the **staging** branch
of the iCitizen frontend repository. The rest of the iCitizen site (polls, communities, login,
budget, articles and so on) is not included. Live on staging: https://staging.icitizen.com/congress

```
frontend/src/containers/
├── CongressMap.js            React page for the /congress route; starts the map
├── CongressMap.css           page styles
└── congressMap/
    ├── initCongressMap.js    the map (d3 + topojson): states, members, graph view, rep card, AI chat
    ├── congressMapMarkup.js  HTML for the map page
    ├── congressMapStyles.css map styles
    ├── constants.js          reps API URL, state lists, colours
    └── senateGraph119.json   co-sponsorship graph exported from Neptune (104 senators, 5,345 edges)
```

## Capstone features in these files
- **Co-sponsorship graph view.** Shown for the 119th Congress Senate. It draws the senator
  network from `senateGraph119.json`, which holds the same graph as `data/senate_graph.json` in
  compact form. It has a "minimum shared bills" slider and a sorted partner list. Clicking a
  partner opens the bills the two senators share, loaded from `/reps/bills/shared`.
- **AI chat panel** on each member's card. It sends the question and chat history to
  `POST /reps/ai/chat` on the iCitizen reps API.
- The **bill panels** use the bill data served by the backend (see `backend/sponsor_bills`).

## Running it
These files run inside the iCitizen React app (React 16, react-scripts 5, `d3` 7,
`topojson-client` 3). To use them:
1. Copy `src/containers/CongressMap.*` and `src/containers/congressMap/` into the app.
2. Install the map libraries: `npm install d3 topojson-client`.
3. Add the route to `Routes.js`:
   `<AppliedRoute path="/congress" exact component={CongressMap} appProps={appProps} />`
4. Run `npm run devStart`.

`CongressMap.js` also imports shared site modules that are not copied here, because they are
not map-specific: `components/AuthPopUp`, `components/ToxicityWarningModal`, `libs/awsLib`
and `libs/checkCommentToxicity`. `constants.js` imports `libs/toxicityAdmin`. All data comes
from the iCitizen reps API (`REPS_API` in `constants.js`).

Generated documentation (JSDoc): `doc/frontend/index.html`.
