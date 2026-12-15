# AutoForm

AI-assisted Google Forms filler. Two ways to use it:

- **Web page** – paste a form link, review the answers, get a **pre-filled link** to open and submit. No account needed, and it works on phones.
- **Chrome extension** – open a form, click **Analyze**, review the answers, click **Fill**. No account needed. Also works for forms that need a Google sign-in, because it runs inside your own browser.

**Live demo:** https://autoform-7lmx.onrender.com

AutoForm never submits a form for you. You check the answers and press Submit yourself.

## Responsible use

AutoForm is built for **educational, accessibility, or authorized testing purposes only**. Use it only on forms you own or have permission to fill or test. Do not use it to give false information, impersonate anyone, or get around a form's rules or limits. You are responsible for every answer you submit.

## How it works

Two LLMs answer every question, and a third is asked only when they disagree. Questions that only you can answer (name, email, USN, dates, rating scales) are left to you, and answers the models are unsure about are not filled unless you tick them.

```
Chrome extension                         Web page
  content.js  reads the form's DOM         paste a form link
  popup.js    POST /api/extension/analyze  POST /api/web/analyze
        \                                   /
         personal-info detector  (name, email, dates, scales -> you)
         LLM council             (2 models vote, a 3rd breaks ties, flags unsure answers)
        /                                   \
  content.js fills the form                POST /api/web/prefill -> pre-filled link
```

### LLM council

| Question type | Rule |
|---|---|
| Multiple choice / Dropdown | Two models answer. If they agree, that is the answer. If not, a third breaks the tie. If all three differ, the main model's answer is used and flagged for review. |
| Checkbox | An option is included if a majority of the answering models chose it. |
| Short text / Paragraph | If two models agree (ignoring case and punctuation) that answer wins, otherwise the strongest model's answer is used. |
| Date, time, rating scale, personal info | Never sent to the AI. You fill these in. |

Safety rules:

- An answer is **flagged for review** (and starts unticked) when the models disagreed, only one answered, they were unsure, or none answered.
- A model answer that is not one of the form's options is discarded, never guessed.
- If a model fails (bad key, retired model, rate limit) it is skipped and the others still vote. A failed voter 1 or 2 also means voter 3 is asked.
- Asking the third model only when needed saves about a third of the AI calls when the first two agree, which helps with Groq's per-minute limits. The popup and web page show a warning naming the model that failed on every question.

### Models

| Role | Model |
|---|---|
| Voter 1: main model, also breaks a three-way split (Groq) | `openai/gpt-oss-120b` |
| Voter 2: a different model family (Groq) | `qwen/qwen3.8-27b` |
| Voter 3: asked only when voters 1 and 2 disagree (Groq) | `openai/gpt-oss-20b` |
| Questions with images (Gemini) | `gemini-3.8-flash` |

Providers retire models. The names are constants at the top of `backend/llm/council.py`, so changing a model is a one-line edit. Gemini is used only for image questions because its free tier allows only a few requests per minute.

### Web version: pre-filled links

A public form page embeds its questions and their field IDs. The server reads that data, the council answers, and AutoForm builds a link such as
`.../viewform?usp=pp_url&entry.123=Hello`. Google opens the form with those answers already filled in.

- Only Google Forms links are accepted (`docs.google.com/forms/...`, `forms.gle/...`), and the server refuses anything else before fetching.
- Forms that need a Google sign-in cannot be read by the server. Use the extension for those.
- Google's embedded data format is not documented. Question types AutoForm does not recognise (for example grids) are listed so you can fill them by hand.

## Tech stack

| Layer | Tech |
|---|---|
| Backend | FastAPI + Uvicorn |
| Accounts | None. The web page and the extension are rate-limited instead |
| LLMs | Groq (3 models) + Gemini (images) |
| Extension | Chrome MV3 (content script + popup) |
| Web UI | One static, mobile-first page (HTML + JS, light/dark theme) |
| Deploy | Docker + Render |

## Setup

### 1. Clone and install

```bash
git clone <repo-url>
cd Auto_Form
python -m venv .venv
.venv\Scripts\activate        # Windows
# source .venv/bin/activate   # macOS/Linux
pip install -r requirements.txt
```

### 2. Environment variables

```bash
cp .env.example .env          # Windows: copy .env.example .env
```

| Variable | Description |
|---|---|
| `GROQ_API_KEY` | Required. From [console.groq.com](https://console.groq.com) |
| `GEMINI_API_KEY` | Optional. From [aistudio.google.com](https://aistudio.google.com). Only used for questions that contain images |
| `APP_URL` | Base URL of the backend, e.g. `http://localhost:8000` |

`.env` is read when the server starts. After editing it, restart Uvicorn.

### 3. Run the backend

```bash
uvicorn backend.main:app --reload
```

Run this from the project root (the folder that contains `backend/`). The web UI is at `http://localhost:8000`. To use another port, add `--port 8001` and update `APP_URL`.

### 4. Install the Chrome extension

1. Open `chrome://extensions` and turn on **Developer mode**.
2. Click **Load unpacked** and select the `extension/` folder (or download it from the web page at `/extension.zip`).
3. After changing extension files, click the reload icon on its card and refresh the Google Form tab.

The extension talks to the deployed server by default. To test against your local server without editing any file, open the popup, right-click → Inspect, and run:

```js
localStorage.setItem('autoform_api', 'http://localhost:8000')
// localStorage.removeItem('autoform_api')   -> back to the deployed server
```

## Usage

**Extension:** open a Google Form → click the AutoForm icon → **Analyze** → fill the "your choice" fields → tick the answers you trust → **Fill**. If the popup says "Could not fill", it lists the questions to fill by hand.

**Web page:** paste the form link → **Analyze** → fill your own fields and tick the AI answers you want → **Generate pre-filled link** → open it, check, and submit. Press the ✕ (or **Start over**) to clear everything and begin again.

**Saved details:** AutoForm can remember the things forms ask again and again, and fill them in next time. They are stored only in your own browser (the page's local storage, or the extension's local storage), never on the server.

- Open the **My details** page from the top menu and fill in what you want once: name, email, phone, USN or roll number, institution, department, year, and optionally gender, date of birth, age and address. Matching questions are filled in automatically and stay editable.
- Name, email, phone, USN or roll number, institution, department and year are also remembered automatically after you generate a link (or press Fill in the extension). They show a "saved" label.
- Gender, date of birth, age and address are only ever saved if you type them into the **My details** page. Other dates and rating scales are never saved.
- Untick "Remember my details" to stop saving, or use "Clear saved details" / "Clear all". Don't use this on a shared computer.
- The web page and the extension keep separate saved details, because browsers store them separately.

**Limits:** there is no login, so the AI endpoints are rate-limited: 8 forms per hour per visitor and 300 per day in total, shared by the web page and the extension. The numbers are constants at the top of `backend/forms/web_routes.py`.

## Tests

```bash
pip install pytest
python -m pytest tests
```

The tests cover the form reader, the link safety checks and the pre-filled link builder, using the real data of a test form. They need no API keys and no network.

## Troubleshooting

| Symptom | Likely cause |
|---|---|
| Popup says "No AI model could answer" | Bad API key or retired model name. Check the Uvicorn log: each failure is printed with the model and the error. |
| `model_not_found` / "no longer available" in the log | The provider retired a model. Change the constant at the top of `backend/llm/council.py`. |
| `rate-limited` lines in the log, or a slow Analyze | Groq's free tier limits requests and tokens per minute. AutoForm waits as long as Groq asks, pauses all calls together and runs at most 4 at a time, so a long form just takes longer. If Groq asks for a very long wait (a daily limit), that model is skipped and the page shows a warning. |
| Extension changes have no effect | Reload the extension at `chrome://extensions`, then refresh the form tab (F5). |
| Web page looks old or does nothing | Hard refresh (Ctrl+F5) so the browser loads the new files. |
| "Too many requests" on the web page | The rate limit was reached. Wait a while, or raise the limits in `backend/forms/web_routes.py`. |
| Popup "Debug" button | Shows what the extension detected on the page, including the raw HTML of the first dropdown and checkbox question. |

## Deployment (Render)

The project includes a `Dockerfile` and `render.yaml`.

1. Push the repo to GitHub.
2. Create a **Web Service** on Render from the repo (or use the Blueprint with `render.yaml`).
3. Set `GROQ_API_KEY`, `GEMINI_API_KEY` and `APP_URL` (your Render URL) in the Render dashboard.
4. Make sure `extension/manifest.json` `host_permissions` includes your Render URL, then reload the extension.

## Project structure

```
backend/
  main.py               FastAPI app, rate limiter, routers, pages (/ and /details), extension.zip
  config.py             Settings loaded from .env (GROQ_API_KEY, GEMINI_API_KEY, APP_URL)
  forms/
    extension_routes.py   POST /api/extension/analyze (used by the extension, rate-limited)
    web_routes.py         POST /api/web/analyze and /api/web/prefill (web page, rate-limited)
    google_form.py        Reads a form's embedded data, builds pre-filled links
    personal_info.py      Detects questions only the user can answer
  llm/
    council.py            3-model voting council, review flags, warnings

extension/
  manifest.json         Chrome MV3 manifest
  content.js            Reads questions from the page and fills answers
  popup.js/html/css     Popup UI
  background.js         Service worker

frontend/
  index.html            The web page (paste a link, review, get a pre-filled link)
  details.html          The "My details" page (served at /details)
  static/css/site.css   Styles shared by both pages
  static/js/webfill.js  Logic for the main page
  static/js/profile.js  Saved-details helper shared by both pages (browser storage only)
  static/js/details.js  Logic for the My details page

tests/
  test_google_form.py   Form reader and pre-filled link tests
```

## Upgrading from the account version

AutoForm used to have accounts, a database and "Connect Google". All of that was removed: no page used it once the web page and the extension became login-free. If you have an old `.env` or Render environment, the old variables (`JWT_SECRET`, `ENCRYPTION_KEY`, `GOOGLE_*`, `DATABASE_URL`) are ignored, and you can delete them. You can also delete `autoform.db`.

## Known limitations

- The extension finds questions through Google's page structure, which can change. The popup's **Debug** button shows what was detected.
- The web version cannot read forms that require sign-in, and does not support grid questions yet.
- Saved details live in one browser on one device. They do not sync between devices.
- In the web version, dates must be `YYYY-MM-DD` and times `HH:MM`; anything else is left blank and reported.
- Free API tiers have per-minute limits, so very long forms may produce warnings.