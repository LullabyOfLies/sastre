# Sastre

One CV, cut to fit each job. "Sastre" is the Filipino and Spanish word for tailor.

Sastre stores a base CV, takes a job link, and makes a version of the CV that uses the keywords of that job posting, so it reads well to hiring portals that sort applicants by keyword match. It only reorders and rewords what is already true in the base CV. A keyword the person does not have is shown as a gap, never written in.

## Status

Working: sign-in with Google, private storage of the base CV, adding a job by link (the title and description are filled in from the link where the site allows a program to read it; LinkedIn and Indeed do not, so their text is pasted), keyword measuring, a rule-based tailored version cut as soon as a job is measured and downloadable as a PDF or a Word file (named after the base CV file and the job title), a keyword match count that compares the base CV with the tailored version for each job, tick boxes for the keywords a CV lacks (a keyword is only ever added when its owner says it is true, and confirmed ones are remembered for later jobs), and a tag report across jobs.

## How it is put together

| Part | Where | Notes |
|---|---|---|
| Front end | `docs/` | Plain HTML, CSS and JavaScript, no build step. Served by GitHub Pages. |
| Database, login, files | Supabase | Schema in `supabase/migrations/`. Row Level Security on every table. |
| Back end | `backend/` | A small Python service on Render. It holds no secret key and acts with the signed-in user's own login, so the database rules decide what it can touch. Reads a job page only where the site's robots.txt allows. |

The front end loads nothing from other sites. The Supabase client library and the fonts are served from `docs/vendor/` and `docs/fonts/`, and a Content Security Policy in `docs/index.html` lets the page talk only to the Supabase project.

## Security rules for this repository

This repository is public.

- No secrets here, ever: no service key, no API key, no password. The key in `docs/js/config.js` is Supabase's publishable key, which is meant to be public.
- No real CVs and no personal data here, not even as test files.
- Access is enforced in the database. Each signed-in user can read and change only their own rows and files, and only while their Google account is on the allow list (`public.allowed_emails`, which is not readable through the API).
- CV files live in a private bucket: PDF or Word only, 5 MB at most, one folder per user, no overwriting.

## Running it locally

Serve the `docs/` folder with any static file server, for example `python -m http.server --directory docs 8000`. Google sign-in only returns to addresses listed in the Supabase project's redirect settings.

## Credits

- Supabase JavaScript client, MIT licence.
- Fonts: Young Serif, Instrument Sans and Courier Prime, each under the SIL Open Font Licence, packaged by Fontsource.
