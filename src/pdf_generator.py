import re
from datetime import datetime
from pathlib import Path

from jinja2 import Template

from src.profile import load_profile
from src.utils import log_step, log_success, log_error


class PDFGenerator:
    def __init__(self, profile_path: str = "config/profile.yaml", cv_path: str = "cv.md"):
        self.profile = load_profile(profile_path)
        self.cv_path = Path(cv_path)
        self.output_dir = Path("output")
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.template_path = Path("templates/cv_template.html")

    async def generate(self, job: dict | None = None, output_name: str = "") -> str | None:
        log_step("Generating ATS-optimized CV PDF...")

        cv_text = ""
        if self.cv_path.exists():
            cv_text = self.cv_path.read_text()

        if not cv_text:
            log_error("No CV found. Create cv.md in the project root.")
            return None

        try:
            from playwright.async_api import async_playwright

            cv_data = self._parse_cv(cv_text)
            html = self._render_html(cv_data, job)

            if not output_name:
                company = job.get("company", "general").lower() if job else "general"
                company = re.sub(r"[^a-z0-9]+", "-", company).strip("-")
                date = datetime.now().strftime("%Y-%m-%d")
                output_name = f"cv-{company}-{date}"

            html_path = self.output_dir / f"{output_name}.html"
            pdf_path = self.output_dir / f"{output_name}.pdf"

            html_path.write_text(html)

            async with async_playwright() as p:
                browser = await p.chromium.launch(headless=True)
                page = await browser.new_page()
                await page.set_content(html, wait_until="networkidle")
                await page.pdf(
                    path=str(pdf_path),
                    format="A4",
                    print_background=True,
                    margin={"top": "0.5in", "right": "0.5in", "bottom": "0.5in", "left": "0.5in"},
                )
                await browser.close()

            log_success(f"PDF generated: {pdf_path}")
            return str(pdf_path)

        except ImportError:
            log_error("Playwright not installed. Run: pip install playwright && playwright install chromium")
            return None
        except Exception as e:
            log_error(f"PDF generation failed: {e}")
            return None

    def _parse_cv(self, cv_text: str) -> dict:
        sections = {
            "name": "",
            "headline": "",
            "summary": "",
            "experience": [],
            "education": [],
            "skills": [],
            "projects": [],
            "certifications": [],
        }

        candidate = self.profile.get("candidate", {})
        sections["name"] = candidate.get("full_name", "")
        sections["headline"] = self.profile.get("narrative", {}).get("headline", "")

        current_section = None
        current_items = []
        current_text = []

        for line in cv_text.split("\n"):
            stripped = line.strip()

            if stripped.startswith("# "):
                if current_section and current_text:
                    sections[current_section] = "\n".join(current_text) if current_section == "summary" else current_items
                current_section = None
                current_items = []
                current_text = []
                continue

            if stripped.startswith("## "):
                if current_section and current_text:
                    sections[current_section] = "\n".join(current_text) if current_section == "summary" else current_items
                heading = stripped[3:].lower()
                current_items = []
                current_text = []

                if "summary" in heading:
                    current_section = "summary"
                elif "experience" in heading or "work" in heading:
                    current_section = "experience"
                elif "education" in heading:
                    current_section = "education"
                elif "skill" in heading:
                    current_section = "skills"
                elif "project" in heading:
                    current_section = "projects"
                elif "certif" in heading:
                    current_section = "certifications"
                else:
                    current_section = None
                continue

            if current_section == "summary":
                current_text.append(stripped)
            elif current_section in ("experience", "education", "projects", "certifications"):
                if stripped.startswith("- ") or stripped.startswith("* "):
                    current_items.append(stripped[2:])
                elif stripped.startswith("### ") or stripped.startswith("**"):
                    item_text = stripped.lstrip("#* ").strip()
                    if item_text:
                        current_items.append(item_text)
                elif stripped:
                    current_items.append(stripped)
            elif current_section == "skills":
                if stripped.startswith("- ") or stripped.startswith("* "):
                    current_items.append(stripped[2:])
                elif stripped:
                    for skill in stripped.split(","):
                        s = skill.strip()
                        if s:
                            current_items.append(s)

        if current_section and current_text:
            sections[current_section] = "\n".join(current_text)
        elif current_section and current_items:
            sections[current_section] = current_items

        return sections

    def _render_html(self, cv_data: dict, job: dict | None = None) -> str:
        template_str = self._get_template()
        template = Template(template_str)

        skills = cv_data.get("skills", [])
        if isinstance(skills, str):
            skills = [s.strip() for s in skills.split(",")]

        job_keywords = []
        if job:
            title_words = re.findall(r"\b\w{3,}\b", job.get("title", "").lower())
            tag_words = [t.lower() for t in job.get("tags", [])]
            desc_words = re.findall(r"\b\w{3,}\b", job.get("description", "").lower())
            job_keywords = list(set(title_words + tag_words + desc_words))[:15]

        return template.render(
            name=cv_data.get("name", ""),
            headline=cv_data.get("headline", ""),
            summary=cv_data.get("summary", ""),
            experience=cv_data.get("experience", []),
            education=cv_data.get("education", []),
            skills=skills,
            projects=cv_data.get("projects", []),
            certifications=cv_data.get("certifications", []),
            job_keywords=job_keywords,
            job=job,
            profile=self.profile,
            generated_date=datetime.now().strftime("%B %Y"),
        )

    def _get_template(self) -> str:
        if self.template_path.exists():
            return self.template_path.read_text()

        return """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<style>
  @page { size: A4; margin: 0.5in; }
  * { margin: 0; padding: 0; box-sizing: border-box; }
  body {
    font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif;
    font-size: 10pt;
    line-height: 1.4;
    color: #1a1a1a;
    background: #fff;
  }
  .header {
    border-bottom: 2px solid #2563eb;
    padding-bottom: 8px;
    margin-bottom: 12px;
  }
  .name {
    font-size: 18pt;
    font-weight: 700;
    color: #1a1a1a;
  }
  .headline {
    font-size: 10pt;
    color: #4b5563;
    margin-top: 2px;
  }
  .contact {
    font-size: 8pt;
    color: #6b7280;
    margin-top: 4px;
  }
  .section-title {
    font-size: 11pt;
    font-weight: 700;
    color: #2563eb;
    text-transform: uppercase;
    letter-spacing: 0.5px;
    margin-top: 14px;
    margin-bottom: 6px;
    border-bottom: 1px solid #e5e7eb;
    padding-bottom: 3px;
  }
  .summary { font-size: 9.5pt; color: #374151; margin-bottom: 8px; }
  .item { margin-bottom: 8px; }
  .item-title { font-weight: 600; font-size: 10pt; color: #1a1a1a; }
  .item-subtitle { font-size: 9pt; color: #4b5563; }
  .item-detail { font-size: 9pt; color: #374151; margin-top: 2px; }
  .skills-grid { display: flex; flex-wrap: wrap; gap: 4px; }
  .skill-tag {
    background: #eff6ff;
    color: #1d4ed8;
    padding: 2px 8px;
    border-radius: 3px;
    font-size: 8pt;
  }
  .keyword-match { background: #dbeafe; font-weight: 600; }
</style>
</head>
<body>
  <div class="header">
    <div class="name">{{ name }}</div>
    {% if headline %}<div class="headline">{{ headline }}</div>{% endif %}
    <div class="contact">
      {{ profile.get('candidate', {}).get('email', '') }}
      {% if profile.get('candidate', {}).get('phone') %} | {{ profile['candidate']['phone'] }}{% endif %}
      {% if profile.get('candidate', {}).get('location') %} | {{ profile['candidate']['location'] }}{% endif %}
      {% if profile.get('candidate', {}).get('linkedin') %} | {{ profile['candidate']['linkedin'] }}{% endif %}
    </div>
  </div>

  {% if summary %}
  <div class="section-title">Professional Summary</div>
  <div class="summary">{{ summary }}</div>
  {% endif %}

  {% if experience %}
  <div class="section-title">Experience</div>
  {% for exp in experience %}
  <div class="item">
    <div class="item-title">{{ exp }}</div>
  </div>
  {% endfor %}
  {% endif %}

  {% if skills %}
  <div class="section-title">Skills</div>
  <div class="skills-grid">
    {% for skill in skills %}
    <span class="skill-tag {% if skill.lower() in job_keywords %}keyword-match{% endif %}">{{ skill }}</span>
    {% endfor %}
  </div>
  {% endif %}

  {% if projects %}
  <div class="section-title">Projects</div>
  {% for proj in projects %}
  <div class="item">
    <div class="item-title">{{ proj }}</div>
  </div>
  {% endfor %}
  {% endif %}

  {% if education %}
  <div class="section-title">Education</div>
  {% for edu in education %}
  <div class="item">
    <div class="item-title">{{ edu }}</div>
  </div>
  {% endfor %}
  {% endif %}

  {% if certifications %}
  <div class="section-title">Certifications</div>
  {% for cert in certifications %}
  <div class="item">
    <div class="item-title">{{ cert }}</div>
  </div>
  {% endfor %}
  {% endif %}
</body>
</html>"""
