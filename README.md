# Naukri Auto Apply

Automate your Naukri.com job search and applications. Scan jobs, evaluate fit, auto-apply with screening question answers, and track everything — all from the CLI.

## Features

- **Job Scanning** — Search Naukri by keywords, location, experience, and recency
- **Smart Evaluation** — Score jobs on title match, keyword relevance, seniority, location, salary, and CV overlap
- **Auto-Apply** — Apply to jobs automatically, handling screening chatbots (text + radio), traditional forms, and multi-select fields
- **Screening Automation** — Auto-answers common screening questions (experience, CTC, notice period, relocation, skills, etc.) from your profile config
- **Application Tracker** — Track all applications with status, deduplication, and daily limits
- **Profile Refresh** — Update your Naukri profile to improve visibility in recruiter searches
- **ATS CV Generator** — Generate tailored, ATS-optimized PDF resumes from your Markdown CV
- **Applied Jobs Viewer** — See all jobs you've already applied to on Naukri

## Prerequisites

- Python 3.10+
- [Node.js](https://nodejs.org/) (required by Playwright)
- Google Chrome installed (Playwright falls back to Chromium if unavailable)

## Installation

```bash
git clone https://github.com/YOUR_USERNAME/naukri_automation.git
cd naukri_automation

python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate

pip install -r requirements.txt
playwright install chromium
```

## Setup

### 1. Initialize config and CV

```bash
naukri-auto setup
```

This creates:
- `config/profile.yaml` — your profile, credentials, and preferences (copied from `config/profile.example.yaml`)
- `cv.md` — your CV in Markdown (template created if missing)
- `data/`, `reports/`, `output/` directories

### 2. Edit your profile

Open `config/profile.yaml` and fill in:

```yaml
candidate:
  full_name: "Your Name"
  email: "your.email@example.com"
  phone: "+91-9876543210"
  location: "Bangalore, Karnataka"

naukri_credentials:
  email: "your.naukri@email.com"
  password: "CHANGE_ME"

resume_path: "/absolute/path/to/your/Resume.pdf"

target_roles:
  primary: ["Senior Software Engineer", "Staff Engineer"]
  keywords_positive: ["python", "backend", "distributed systems"]
  keywords_negative: ["intern", "fresher"]

screening_answers:
  total_experience_years: 5
  notice_period: "30 Days"
  current_location: "Bangalore"
  willing_to_relocate: true
  skills_experience:
    Python: 5
    AWS: 3
```

### 3. Set environment variables (recommended)

```bash
export NAUKRI_EMAIL="your.naukri@email.com"
export NAUKRI_PASSWORD="your_password"
```

Environment variables take priority over `profile.yaml` — use them to avoid storing credentials in a file.

### 4. Edit your CV

Edit `cv.md` with your professional details. See `cv.example.md` for the expected format.

### 5. Verify setup

```bash
naukri-auto doctor
```

## Usage

### Scan for jobs

```bash
# Uses keywords from your profile
naukri-auto scan

# Custom keywords and location
naukri-auto scan -k "python developer" -k "backend engineer" -l "Bangalore"

# Only fresh postings, more pages
naukri-auto scan --fresh --pages 5
```

### Auto-apply to jobs

```bash
# Apply using profile keywords (interactive browser)
naukri-auto apply

# Dry run — see what would be applied to
naukri-auto apply --dry-run

# Limit applications and set location
naukri-auto apply -k "senior python" -l "Remote" --max-jobs 10
```

### Apply to a specific job URL

```bash
naukri-auto apply-url "https://www.naukri.com/job-listings-..."
```

### View application tracker

```bash
naukri-auto tracker
naukri-auto tracker --limit 20
```

### Update your Naukri profile

```bash
naukri-auto update-profile
```

### View applied jobs on Naukri

```bash
naukri-auto applied
```

### Evaluate saved jobs (no browser needed)

```bash
naukri-auto evaluate
```

### Generate ATS-optimized CV PDF

```bash
naukri-auto pdf
naukri-auto pdf --job-url "https://www.naukri.com/job-listings-..."
```

## Project Structure

```
naukri_automation/
├── config/
│   └── profile.example.yaml   # Template — copy to profile.yaml
├── cv.example.md               # Template — copy to cv.md
├── data/                       # Application tracking data (gitignored)
├── output/                     # Generated PDFs (gitignored)
├── reports/                    # Job evaluation reports (gitignored)
├── scripts/
│   └── update_profile_cron.sh  # Cron job for daily profile refresh
├── src/
│   ├── main.py                 # CLI entry point (Click commands)
│   ├── naukri_bot.py           # Browser automation: login, apply, profile update
│   ├── scanner.py              # Job search and scanning
│   ├── evaluator.py            # Job scoring and ranking
│   ├── tracker.py              # Application tracking (TSV-based)
│   ├── pdf_generator.py        # ATS CV PDF generation
│   ├── profile.py              # Profile/config loader
│   └── utils.py                # Logging, delays, display helpers
├── templates/
│   └── cv_template.html        # Jinja2 HTML template for CV PDF
├── requirements.txt
└── setup.py
```

## How Scoring Works

Jobs are evaluated on 6 dimensions with weighted scores:

| Dimension | Weight | Description |
|-----------|--------|-------------|
| Title Match | 25% | How well the job title matches your target roles |
| Keyword Match | 20% | Overlap with your positive keywords |
| Seniority Match | 15% | Whether seniority level matches your preferences |
| Location Match | 15% | Proximity to your preferred cities / remote preference |
| Salary Match | 15% | Alignment with your expected CTC range |
| Company Relevance | 10% | CV skill overlap with job description |

Scores range from 0–5 with recommendations:
- **4.5+** STRONG MATCH — Apply immediately
- **4.0+** GOOD MATCH — Worth applying
- **3.5+** DECENT — Apply selectively
- **2.5+** WEAK — Not recommended
- **<2.5** POOR — Skip

## Screening Automation

The bot automatically answers common Naukri screening questions from your `profile.yaml`:

- **Text input**: Total/relevant experience, notice period, current/expected CTC, current location, education, phone, email
- **Radio/checkbox**: Fresher vs experienced, relocation willingness, night/rotational shifts, employment gap, passport validity
- **Skill-specific**: Years of experience per skill from `skills_experience` map
- **Multi-select**: Skill dropdowns matched against your profile

## Scheduling

To automatically refresh your profile daily (improves visibility to recruiters):

```bash
# Add to crontab
crontab -e
# Run at 10:00 AM IST
0 10 * * * /path/to/naukri_automation/scripts/update_profile_cron.sh
```

Edit `scripts/update_profile_cron.sh` to set your project directory.

## Security Notes

- **Never commit** `config/profile.yaml` or `cv.md` — they contain personal data and are gitignored
- Use environment variables (`NAUKRI_EMAIL`, `NAUKRI_PASSWORD`) instead of storing credentials in config
- The bot runs in visible browser mode by default so you can monitor and intervene
- Daily application limits prevent spam (configurable in `profile.yaml`)

## Limitations

- Naukri may require CAPTCHA or OTP during login — the bot pauses for manual intervention
- External apply jobs (redirect to company site) are skipped automatically
- Headless mode may be detected and blocked by Naukri — use `--no-headless` (default)
- Naukri's DOM changes frequently; selectors may need updates over time

## License

MIT
