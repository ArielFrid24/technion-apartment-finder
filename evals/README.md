# Evaluations

The tests that will measure the language-model parts. They are built before the agent, so the agent is measured from its first day.

## 1. Requests to search forms: `search_requests.yaml`

Forty requests as students would write them, in Hebrew and English, each with the search form it should produce and the parts that go to search by meaning. This measures structured extraction: turning a request into the form.

Each case has a `kind`:

| Kind | Meaning | How it will be scored |
|---|---|---|
| `plain` | One clear reading | Field by field against the expected form |
| `convention` | A vague word that needs an agreed number | Field by field, using the conventions below |
| `ambiguous` | More than one fair reading | The expected form, or a question back to the user, both count |
| `limitation` | The form cannot express the request | Correct only if the answer says so instead of pretending |

### Conventions (agreed by Ariel 2026-10-17; given to the agent in its instructions)

| Words | Taken as |
|---|---|
| "near the Technion", "walking distance" | At most a 15 minute walk to a gate |
| "close to" an everyday place (supermarket, bus stop, pharmacy, kindergarten) | Within 400 m |
| "close to" a less frequent trip (mall, train station) | Within 1 km |
| "near a gym" | Within 800 m, of either map kind used for gyms |
| "cheap" | At most 2,500 shekels, below the median of 3,000, or ask |
| "high floor" | Floor 4 and up, or ask |
| A date without a year | The next such date after the day of the run |
| "every N minutes in the morning" | 120 / N departures between 07:00 and 09:00 |
| A direct bus with no time stated | At most 30 minutes door to door |
| "N roommates", "N bedrooms" | N + 1 rooms: Israeli room counts include the living room |
| A price per person | Times the number of people, for the price of the flat |

`backend/tests/test_eval_requests.py` checks that every expected form is valid and names only features, places and neighbourhoods that exist, so the file cannot drift out of date unnoticed.

## 2. Search by meaning: judged by a person

Twelve fuzzy queries ("quiet", "bright", "sea view" and so on), each with 15 ads to mark as relevant or not: 180 judgements in all.

The ads for each query come from two methods, so the score is fair (this is called pooling):

- the 8 best by meaning from our embedding model;
- 6 chosen at random from ads containing one of the query's key words;
- 1 random ad, as a check on the judging.

They are shuffled, so the person judging cannot tell which method found which ad.

**To judge**: open `data/evals/retrieval_to_label.csv` in Excel. In the `relevant` column write `1` if the ad really matches the query and `0` if not. Judge the ad's text only, as a student reading it would. The sheet holds real ad text, so it stays in the git-ignored `data/` folder.

Rebuild the sheet with `uv run python -m apartments.evals.retrieval_sheet` in `pipeline/` (this overwrites any judgements in it).

## Status

- Requests: 40 cases, reviewed by Ariel on 2026-10-17; the conventions above are agreed as written. Ariel may add
  their own requests later. Scoring comes with the agent.
- Search by meaning: judged by Ariel on 2026-10-17, marking only the irrelevant ads with 0, so a blank means
  relevant. The `central` query was dropped as not something students search for. The labels are in
  `data/evals/retrieval_labels.csv` (165 judgements, 11 queries), separate from the sheet so that rebuilding the
  sheet cannot overwrite them. Score them with `uv run python -m apartments_api.eval_retrieval` in `backend/`.
- Hybrid retrieval (2026-10-17): precision@5 / @8 among judged ads, meaning 0.85 / 0.84, words 0.93 / 0.92,
  hybrid 0.96 / 0.88. Words and hybrid rank many unjudged ads high, so this is not yet fair. Second round:
  `data/evals/retrieval_to_label_round2.csv` (120 ads; rebuild with `--round-two`). Judge it the same way, then
  copy its rows into `retrieval_labels.csv`.
- Limits (project review, 2026-10-17): 78% of the judged ads are relevant, so a random ordering of them already
  scores about 0.8; the word search was tuned on these same 11 queries; one judge; no intervals. These numbers do
  not rank the methods. Needed for that: a random-order baseline, paired tests over queries, new queries kept for
  testing only, a frozen copy of the ads, and a second judge on a subset.

## 3. Whole flat or a room: judged by a person

The source site has no field for a room in a shared flat, so such ads look like whole flats, often at a price per person. These labels measure three ways of telling them apart: the current rule (a price per room under 500), a simple text classifier, and a language model reading the ad.

`data/evals/room_to_label.csv` holds 150 ads, made by `uv run python -m apartments.evals.room_sheet` in `pipeline/`. They are over-sampled from the hard cases (every ad the rule flags, ads that mention roommates, ads at 500 to 800 shekels a room) plus 32 at random; which group each came from is in a separate file, so it cannot sway the labelling. Scores are reported per group and re-weighted to all ads.

**The question for each ad: what does the price buy?**

| Write | When |
|---|---|
| `W` | The whole flat. This includes a flat that allows or suits roommates, if the price is for all of it. |
| `R` | One room or one person's share: "a room in a flat of 4", "1,400 per roommate", "looking for a third roommate". |
| `?` | The ad does not say enough to tell. |

Fill in every row; a blank is not read as anything, except for ads of 1 or 2 rooms: those are whole flats by Ariel's rule (Israeli room counts include the living room, so there is at most one bedroom to share), and a blank there is read as `W`. Of 1,165 such ads, one (a 2-room flat at a price per roommate) reads otherwise. Sheets made after 2026-10-22 leave them out. Judge from the ad as a student would read it, using the price, rooms and size shown next to it. Save as CSV UTF-8.
