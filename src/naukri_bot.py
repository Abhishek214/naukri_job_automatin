import asyncio
import os
import random
import re
from datetime import datetime
from pathlib import Path

from playwright.async_api import async_playwright, Page, Browser, BrowserContext

from src.profile import load_profile
from src.tracker import ApplicationTracker
from src.utils import (
    human_delay,
    random_mouse_move,
    extract_salary_lakhs,
    log_step,
    log_success,
    log_error,
    log_warning,
    log_info,
)


class NaukriBot:
    NAUKRI_BASE = "https://www.naukri.com"
    LOGIN_URL = "https://www.naukri.com/nlogin/login"
    SEARCH_URL = "https://www.naukri.com/jobapi/v3/search"
    JOBS_URL = "https://www.naukri.com/mnjuser/homepage"

    def __init__(self, profile_path: str = "config/profile.yaml", headless: bool = False):
        self.profile = load_profile(profile_path)
        self.headless = headless
        self.browser: Browser | None = None
        self.context: BrowserContext | None = None
        self.page: Page | None = None
        self.tracker = ApplicationTracker()
        self.session_applied = 0
        self.session_date = datetime.now().strftime("%Y-%m-%d")
        self.max_per_day = self.profile.get("search_preferences", {}).get(
            "max_applications_per_day", 30
        )
        self.apply_delay = self.profile.get("search_preferences", {}).get(
            "apply_delay_seconds", 15
        )

    async def start(self):
        log_step("Launching browser...")
        self._playwright = await async_playwright().start()
        try:
            self.browser = await self._playwright.chromium.launch(
                channel="chrome",
                headless=self.headless,
                args=[
                    "--no-sandbox",
                    "--disable-dev-shm-usage",
                    "--window-size=1366,768",
                ],
            )
        except Exception:
            log_warning("System Chrome not found, falling back to Playwright Chromium (may be blocked by Naukri)")
            self.browser = await self._playwright.chromium.launch(
                headless=self.headless,
                args=[
                    "--disable-blink-features=AutomationControlled",
                    "--no-sandbox",
                    "--disable-dev-shm-usage",
                ],
            )
        self.context = await self.browser.new_context(
            viewport={"width": 1366, "height": 768},
            locale="en-IN",
            timezone_id="Asia/Kolkata",
        )
        self.page = await self.context.new_page()
        log_success("Browser launched")

    async def close(self):
        if self.context:
            await self.context.close()
        if self.browser:
            await self.browser.close()
        if hasattr(self, "_playwright"):
            await self._playwright.stop()
        log_info("Browser closed")

    async def login(self) -> bool:
        log_step("Logging into Naukri...")

        email = os.environ.get("NAUKRI_EMAIL") or self.profile.get(
            "naukri_credentials", {}
        ).get("email", "")
        password = os.environ.get("NAUKRI_PASSWORD") or self.profile.get(
            "naukri_credentials", {}
        ).get("password", "")

        if not email or not password:
            log_error("Naukri credentials not found. Set NAUKRI_EMAIL and NAUKRI_PASSWORD env vars or fill config/profile.yaml")
            return False

        await self.page.goto(self.LOGIN_URL, wait_until="domcontentloaded")
        await human_delay(2, 4)

        try:
            email_input = self.page.locator('#usernameField, input[inputmode="email"]').first
            await email_input.wait_for(state="visible", timeout=10000)
            await random_mouse_move(self.page)
            await email_input.click()
            await human_delay(0.3, 0.8)
            for char in email:
                await email_input.type(char, delay=random.randint(50, 150))
            await human_delay(0.5, 1.0)

            password_input = self.page.locator('#passwordField, input[type="password"]').first
            await password_input.wait_for(state="visible", timeout=10000)
            await random_mouse_move(self.page)
            await password_input.click()
            await human_delay(0.3, 0.8)
            for char in password:
                await password_input.type(char, delay=random.randint(50, 150))
            await human_delay(0.5, 1.0)

            login_btn = self.page.locator('button.blue-btn, button:has-text("Login")').first
            await login_btn.wait_for(state="visible", timeout=10000)
            await random_mouse_move(self.page)
            await login_btn.click()

            await self.page.wait_for_load_state("networkidle", timeout=30000)
            await human_delay(3, 5)

            current_url = self.page.url
            if "mynaukri" in current_url or "mnjuser" in current_url or "nlogin/login" not in current_url:
                log_success("Login successful!")
                return True
            else:
                log_error("Login may have failed. Current URL: " + current_url)
                return False

        except Exception as e:
            log_error(f"Login error: {e}")
            return False

    async def search_jobs(self, keyword: str, location: str = "", experience: str = "") -> list[dict]:
        log_step(f"Searching jobs: keyword='{keyword}', location='{location}'")

        search_slug = re.sub(r"[^a-z0-9]+", "-", keyword.lower()).strip("-")
        search_url = f"{self.NAUKRI_BASE}/{search_slug}-jobs"
        if location:
            loc_slug = re.sub(r"[^a-z0-9]+", "-", location.lower()).strip("-")
            search_url += f"-in-{loc_slug}"

        await self.page.goto(search_url, wait_until="domcontentloaded")
        await human_delay(2, 4)

        if experience:
            try:
                exp_selectors = [
                    'select[name*="exp"], .exp-dropdown select',
                    'select[name="experience"], #experience'
                ]
                for sel in exp_selectors:
                    try:
                        exp_select = self.page.locator(sel).first
                        await exp_select.select_option(experience)
                        log_info(f"Applied experience filter: {experience}")
                        break
                    except Exception:
                        continue
            except Exception:
                log_warning(f"Could not apply experience filter: {experience}")

        jobs = await self._extract_job_listings()
        log_success(f"Found {len(jobs)} jobs for '{keyword}'")
        return jobs

    async def _extract_job_listings(self) -> list[dict]:
        jobs = []
        try:
            await self.page.wait_for_selector(
                'div.srp-jobtuple-wrapper, [data-job-id]',
                timeout=15000,
            )
        except Exception:
            log_warning("No job listings found on page")
            return jobs

        job_cards = await self.page.query_selector_all(
            'div.srp-jobtuple-wrapper'
        )

        for card in job_cards:
            try:
                job = await self._parse_job_card(card)
                if job:
                    jobs.append(job)
            except Exception as e:
                log_warning(f"Error parsing job card: {e}")
                continue

        return jobs

    async def _parse_job_card(self, card) -> dict | None:
        title_el = await card.query_selector('a.title')
        if not title_el:
            return None

        title = (await title_el.inner_text()).strip()
        job_url = await title_el.get_attribute("href")
        if job_url and not job_url.startswith("http"):
            job_url = self.NAUKRI_BASE + job_url

        company_el = await card.query_selector('a.comp-name')
        company = (await company_el.inner_text()).strip() if company_el else "Unknown"

        location_el = await card.query_selector('span.locWdth')
        location = (await location_el.inner_text()).strip() if location_el else ""

        salary_el = await card.query_selector('span.sal, .salary')
        salary_text = (await salary_el.inner_text()).strip() if salary_el else "Not Disclosed"

        experience_el = await card.query_selector('span.expwdth')
        experience = (await experience_el.inner_text()).strip() if experience_el else ""

        tags = []
        tag_els = await card.query_selector_all('ul.tags-gt li.tag-li, ul.tags li')
        for tag_el in tag_els[:6]:
            tag_text = (await tag_el.inner_text()).strip()
            if tag_text:
                tags.append(tag_text)

        description_el = await card.query_selector('.job-desc')
        description = (await description_el.inner_text()).strip() if description_el else ""

        posted_el = await card.query_selector('.job-post-day')
        posted = (await posted_el.inner_text()).strip() if posted_el else ""

        job_id = await card.get_attribute("data-job-id") or ""
        if not job_id and job_url:
            id_match = re.search(r"(\d{8,})", job_url)
            if id_match:
                job_id = id_match.group(1)

        return {
            "id": job_id,
            "title": title,
            "url": job_url or "",
            "company": company,
            "location": location,
            "salary": salary_text,
            "experience": experience,
            "tags": tags,
            "description": description,
            "posted": posted,
            "found_date": datetime.now().strftime("%Y-%m-%d"),
        }

    async def apply_to_job(self, job: dict) -> dict:
        result = {
            "job_id": job.get("id", ""),
            "title": job.get("title", ""),
            "company": job.get("company", ""),
            "url": job.get("url", ""),
            "status": "pending",
            "error": None,
            "timestamp": datetime.now().isoformat(),
        }

        if not job.get("url"):
            result["status"] = "skipped"
            result["error"] = "No URL"
            return result

        already_applied = self.tracker.is_applied(job.get("id", ""))
        if already_applied:
            result["status"] = "already_applied"
            result["error"] = "Already applied to this job"
            log_info(f"Already applied to {job['company']} - {job['title']}")
            return result

        if self.session_applied >= self.max_per_day:
            result["status"] = "daily_limit"
            result["error"] = f"Daily limit of {self.max_per_day} reached"
            log_warning(f"Daily application limit reached ({self.max_per_day})")
            return result

        log_step(f"Applying to: {job['company']} - {job['title']}")

        try:
            await self.page.goto(job["url"], wait_until="domcontentloaded")
            await human_delay(2, 4)

            # Check for external apply button first
            company_site_btn = self.page.locator(
                '#company-site-button, button.company-site-button'
            ).first
            try:
                if await company_site_btn.is_visible(timeout=3000):
                    result["status"] = "external_apply"
                    result["error"] = "Apply on company site - skipping"
                    log_info(f"Skipping {job['title']} (external apply)")
                    return result
            except Exception:
                pass

            # Locate quick apply button
            apply_btn_selectors = [
                '#apply-button',
                'button.apply-button',
                'button:has-text("Apply")',
            ]

            apply_btn = None
            for selector in apply_btn_selectors:
                try:
                    btn = self.page.locator(selector).first
                    if await btn.is_visible(timeout=2000):
                        apply_btn = btn
                        break
                except Exception:
                    continue

            if not apply_btn:
                result["status"] = "no_apply_button"
                result["error"] = "Could not find Apply button"
                log_warning(f"No Apply button found for {job['title']}")
                return result

            await random_mouse_move(self.page)
            await apply_btn.click()
            await human_delay(2, 4)

            await self._handle_application_form(job)

            await self.page.wait_for_load_state("networkidle", timeout=15000)
            await human_delay(1, 2)

            success = await self._check_application_success()
            if success:
                result["status"] = "applied"
                self.session_applied += 1
                self.tracker.record_application(job, "applied")
                log_success(f"Applied to {job['company']} - {job['title']} ({self.session_applied}/{self.max_per_day})")
            else:
                result["status"] = "uncertain"
                result["error"] = "Could not confirm application success"
                self.tracker.record_application(job, "uncertain")
                log_warning(f"Application status uncertain for {job['title']}")

        except Exception as e:
            result["status"] = "error"
            result["error"] = str(e)
            self.tracker.record_application(job, "error")
            log_error(f"Error applying to {job['title']}: {e}")

        delay = self.apply_delay + random.uniform(-3, 5)
        delay = max(8, delay)
        log_info(f"Waiting {delay:.0f}s before next application...")
        await human_delay(delay, delay + 3)

        return result

    async def _handle_application_form(self, job: dict):
        try:
            # Wait for the form to appear  
            await self.page.wait_for_load_state("networkidle", timeout=15000)
            await human_delay(1, 2)

            screening = self.profile.get("screening_answers", {})
            if not screening:
                log_warning("No screening answers found in config")
                screening = {}

            # Wait for form elements
            await human_delay(2, 3)

            # Find all interactable form elements
            all_inputs = await self.page.query_selector_all("input, select, textarea")
            form_elements = []
            for inp in all_inputs:
                try:
                    if await inp.is_visible(timeout=1000):
                        info = await inp.evaluate("""el => ({
                            tag: el.tagName,
                            type: el.type || el.tagName.toLowerCase(),
                            name: el.name || '',
                            id: el.id || '',
                            placeholder: el.placeholder || '',
                            className: (el.className || '').toString(),
                            text: (el.innerText || '').substring(0, 100)
                        })""")
                        form_elements.append({
                            'element': inp,
                            'info': info
                        })
                except Exception:
                    continue

            # Log all form elements for debugging
            log_info("Found form elements:")
            for i, elem in enumerate(form_elements):
                info = elem['info']
                log_info(f"  {i+1}. Type: {info['type']}, ID: {info['id']}, Name: {info['name']}, Placeholder: {info['placeholder'][:50]}...")

            # Fill fields based on known patterns - with extended selectors and more robust matching
            filled_count = 0
            for elem in form_elements:
                el = elem['element']
                info = elem['info']
                
                field_id = info.get('id', '').lower()
                field_name = info.get('name', '').lower()
                field_placeholder = info.get('placeholder', '').lower()
                field_label = info.get('text', '').lower()
                field_class = info.get('className', '').lower()
                
                # Enhanced field detection logic
                def matches_field(field_type, text_check):
                    if isinstance(text_check, str):
                        text_check = [text_check]
                    return any(check in field_label or check in field_placeholder or check in field_name or check in field_class 
                              for check in text_check) and info.get('type') in field_type
                
                # Handle experience field 
                if matches_field(['text', 'number'], ['experience', 'exp', 'year']):
                    # Set experience years
                    if any(key in field_placeholder or key in field_name for key in ['year', 'experience']):
                        years = screening.get("total_experience_years", 4)
                        try:
                            await el.fill(str(years))
                            await human_delay(0.5, 1.0)
                            filled_count += 1
                            log_info(f"Filled experience with: {years} years")
                        except Exception as e:
                            log_warning(f"Could not fill experience field: {e}")
                            continue
                    elif 'month' in field_placeholder or 'month' in field_name:
                        months = screening.get("total_experience_months", 0)
                        try:
                            await el.fill(str(months))
                            await human_delay(0.5, 1.0)
                            filled_count += 1
                            log_info(f"Filled experience with: {months} months")
                        except Exception as e:
                            log_warning(f"Could not fill experience month field: {e}")
                            continue

                elif matches_field(['text'], ['location', 'city', 'state', 'area']):
                    location = screening.get("current_location", "Bangalore")
                    try:
                        await el.fill(location)
                        await human_delay(0.5, 1.0)
                        filled_count += 1
                        log_info(f"Filled location with: {location}")
                    except Exception as e:
                        log_warning(f"Could not fill location field: {e}")
                        continue

                elif matches_field(['text'], ['notice']):
                    notice = screening.get("notice_period", "30 Days")
                    try:
                        await el.fill(notice)
                        await human_delay(0.5, 1.0)
                        filled_count += 1
                        log_info(f"Filled notice period with: {notice}")
                    except Exception as e:
                        log_warning(f"Could not fill notice period field: {e}")
                        continue

                elif matches_field(['text'], ['salary', 'ctc', 'current', 'expected']):
                    if any(key in field_label or key in field_name or key in field_placeholder 
                          for key in ['current', 'present']):
                        ctc = screening.get("current_ctc", "20 LPA")
                        try:
                            await el.fill(ctc)
                            await human_delay(0.5, 1.0)
                            filled_count += 1
                            log_info(f"Filled current CTC with: {ctc}")
                        except Exception as e:
                            log_warning(f"Could not fill current CTC field: {e}")
                            continue
                    elif any(key in field_label or key in field_name or key in field_placeholder 
                            for key in ['expected', 'future']):
                        expected_ctc = screening.get("expected_ctc", "25-40 LPA")
                        try:
                            await el.fill(expected_ctc)
                            await human_delay(0.5, 1.0)
                            filled_count += 1
                            log_info(f"Filled expected CTC with: {expected_ctc}")
                        except Exception as e:
                            log_warning(f"Could not fill expected CTC field: {e}")
                            continue

                elif matches_field(['text'], ['education', 'degree', 'qualification']):
                    education = screening.get("highest_education", "B.Tech")
                    try:
                        await el.fill(education)
                        await human_delay(0.5, 1.0)
                        filled_count += 1
                        log_info(f"Filled education with: {education}")
                    except Exception as e:
                        log_warning(f"Could not fill education field: {e}")
                        continue

                elif matches_field(['text'], ['team']):
                    team = screening.get("team_size_managed", 5)
                    try:
                        await el.fill(str(team))
                        await human_delay(0.5, 1.0)
                        filled_count += 1
                        log_info(f"Filled team size with: {team}")
                    except Exception as e:
                        log_warning(f"Could not fill team size field: {e}")
                        continue

                elif (info.get('type') == 'text' and 
                      (matches_field(['text'], ['skill', 'experience']) or 
                       'skill' in field_name or 'skill' in field_placeholder)):
                    skills = screening.get("skills_experience", {})
                    if skills:
                        # Match skills using comprehensive matching
                        skill_match_patterns = [
                            ('python', ['python']),
                            ('machine learning', ['ml', 'machine learning']),
                            ('deep learning', ['dl', 'deep learning']),
                            ('computer vision', ['computer vision', 'cv']),
                            ('natural language processing', ['nlp', 'natural language processing']),
                            ('generative ai', ['generative', 'generative ai']),
                            ('llm', ['llm']),
                            ('rag', ['rag']),
                            ('fastapi', ['fastapi']),
                            ('pytorch', ['pytorch']),
                            ('tensorflow', ['tensorflow']),
                            ('aws', ['aws']),
                            ('azure', ['azure']),
                            ('docker', ['docker']),
                            ('kubernetes', ['kubernetes', 'k8s']),
                            ('sql', ['sql']),
                            ('mongodb', ['mongodb']),
                        ]
                        
                        matched_skill = None
                        matched_years = None
                        
                        for skill_name, patterns in skill_match_patterns:
                            if any(pattern in field_name or pattern in field_placeholder or pattern in field_label 
                                   for pattern in patterns) and skill_name in skills:
                                matched_skill = skill_name
                                matched_years = skills[skill_name]
                                break
                        
                        if matched_skill:
                            try:
                                await el.fill(str(matched_years))
                                await human_delay(0.5, 1.0)
                                filled_count += 1
                                log_info(f"Filled skill {matched_skill} with: {matched_years} years")
                            except Exception as e:
                                log_warning(f"Could not fill skill field {matched_skill}: {e}")
                                continue

                elif info.get('type') == 'checkbox':
                    # Handle checkboxes like gap year, night shifts, etc.
                    if any(key in field_label or key in field_name or key in field_placeholder 
                          for key in ['gap', 'gap year']):
                        has_gap = screening.get("has_gap", False)
                        try:
                            if has_gap:
                                await el.check()
                            else:
                                await el.uncheck()
                            await human_delay(0.5, 1.0)
                            filled_count += 1
                            log_info(f"Set gap year checkbox to: {has_gap}")
                        except Exception as e:
                            log_warning(f"Could not set gap year checkbox: {e}")
                            continue
                    elif any(key in field_label or key in field_name or key in field_placeholder 
                            for key in ['night', 'shift']):
                        night_shift = screening.get("comfortable_night_shifts", False)
                        try:
                            if night_shift:
                                await el.check()
                            else:
                                await el.uncheck()
                            await human_delay(0.5, 1.0)
                            filled_count += 1
                            log_info(f"Set night shift checkbox to: {night_shift}")
                        except Exception as e:
                            log_warning(f"Could not set night shift checkbox: {e}")
                            continue
                    elif any(key in field_label or key in field_name or key in field_placeholder 
                            for key in ['relocate', 'willing', 'location']):
                        willing_to_relocate = screening.get("willing_to_relocate", True)
                        try:
                            if willing_to_relocate:
                                await el.check()
                            else:
                                await el.uncheck()
                            await human_delay(0.5, 1.0)
                            filled_count += 1
                            log_info(f"Set relocation checkbox to: {willing_to_relocate}")
                        except Exception as e:
                            log_warning(f"Could not set relocation checkbox: {e}")
                            continue

            log_info(f"Successfully filled {filled_count} form fields")

            # Handle cover letter with multiple fallbacks
            cover_letter_selectors = [
                'textarea[name="coverLetter"]',
                'textarea[placeholder*="cover"]',
                'textarea[placeholder*="message"]',
                'textarea.form-control',
                'textarea[name="message"]',
                'textarea[id*="cover"]',
                'textarea[aria-label*="cover"]',
                'textarea[aria-label*="message"]',
                'textarea[aria-label*="cover letter"]',
                'textarea[name="cover_letter"]',
                'textarea[id*="message"]',
            ]

            cover_filled = False
            for selector in cover_letter_selectors:
                try:
                    textarea = self.page.locator(selector).first
                    if await textarea.is_visible(timeout=2000):
                        cover_text = self._generate_cover_letter(job)
                        await textarea.fill(cover_text)
                        await human_delay(0.5, 1.0)
                        log_info("Cover letter filled")
                        cover_filled = True
                        break
                except Exception:
                    continue

            if not cover_filled:
                log_warning("No cover letter textarea found with standard selectors, trying alternative...")
                # Try to find any textarea
                try:
                    textareas = await self.page.query_selector_all('textarea')
                    for ta in textareas:
                        if await ta.is_visible(timeout=1000):
                            cover_text = self._generate_cover_letter(job)
                            await ta.fill(cover_text)
                            await human_delay(0.5, 1.0)
                            log_info("Cover letter filled via alternative method")
                            cover_filled = True
                            break
                except Exception:
                    pass

            # Submit form with fallback logic
            submit_try_count = 0
            max_submit_tries = 3
            
            while submit_try_count < max_submit_tries:
                submit_selectors = [
                    # Standard submit buttons
                    'button:has-text("Submit")',
                    'button:has-text("Send")',
                    'button:has-text("Apply")',
                    'button:has-text("Continue")',
                    'button:has-text("Complete")',
                    # Form submission buttons
                    'input[type="submit"]',
                    'button[type="submit"]',
                    '.submit-btn',
                    'button.submit',
                    'button:has-text("Save")',
                    'button:has-text("Save & Continue")',
                    'button:has-text("Review & Submit")',
                    'button:has-text("Finalize Application")',
                    '.btn-submit',
                    '#submitBtn',
                ]

                submitted = False
                for selector in submit_selectors:
                    try:
                        submit_btn = self.page.locator(selector).first
                        if await submit_btn.is_visible(timeout=2000):
                            await random_mouse_move(self.page)
                            await submit_btn.click()
                            await human_delay(3, 5)
                            log_success("Form submitted")
                            submitted = True
                            break
                    except Exception as e:
                        log_warning(f"Submit button check failed: {selector}, error: {e}")
                        continue

                if submitted:
                    break
                    
                submit_try_count += 1
                await human_delay(2, 3)

            # Final fallback: if we're on the same page, try clicking what looks like a submit button
            if not submitted:
                log_warning("Attempting final fallback submission...")
                try:
                    # Find button that could be a submit button using less specific matching
                    btns = await self.page.query_selector_all('button')
                    for btn in btns:
                        try:
                            text = (await btn.inner_text()).lower().strip()
                            if 'submit' in text or 'apply' in text or 'continue' in text or 'save' in text:
                                await random_mouse_move(self.page)
                                await btn.click()
                                await human_delay(3, 5)
                                log_success("Form submitted via fallback")
                                submitted = True
                                break
                        except Exception:
                            continue
                except Exception:
                    pass

        except Exception as e:
            log_error(f"Error handling application form: {e}")
            import traceback
            traceback.print_exc()

        except Exception as e:
            log_warning(f"Error handling application form: {e}")
            # Take screenshot for debugging
            try:
                await self.page.screenshot(path="debug_form_error.png", full_page=True)
                log_info("Screenshot saved as debug_form_error.png")
            except:
                pass
            # Final attempt to submit
            try:
                submit_btn = self.page.locator('button:has-text("Submit"), input[type="submit"]')
                if await submit_btn.is_visible(timeout=2000):
                    await submit_btn.click()
                    log_info("Final form submission attempt")
            except Exception:
                pass

        except Exception as e:
            log_warning(f"Error handling application form: {e}")
            # Take screenshot for debugging
            try:
                await self.page.screenshot(path="debug_form_error.png", full_page=True)
                log_info("Screenshot saved as debug_form_error.png")
            except:
                pass
            # Final attempt to submit
            try:
                submit_btn = self.page.locator('button:has-text("Submit"), input[type="submit"]')
                if await submit_btn.is_visible(timeout=2000):
                    await submit_btn.click()
                    log_info("Final form submission attempt")
            except Exception:
                pass

    async def _check_application_success(self) -> bool:
        success_indicators = [
            "application submitted",
            "applied successfully",
            "thank you for applying",
            "your application has been",
            "application sent",
            "already applied",
        ]

        try:
            page_text = (await self.page.inner_text("body")).lower()
            for indicator in success_indicators:
                if indicator in page_text:
                    return True
        except Exception:
            pass

        try:
            success_elements = await self.page.query_selector_all(
                '.success-msg, .applied-msg, .toast-success, [class*="success"], [class*="applied"]'
            )
            if success_elements:
                return True
        except Exception:
            pass

        return False

    def _generate_cover_letter(self, job: dict) -> str:
        profile = self.profile
        candidate = profile.get("candidate", {})
        narrative = profile.get("narrative", {})
        superpowers = narrative.get("superpowers", [])

        name = candidate.get("full_name", "Candidate")
        headline = narrative.get("headline", "")
        exit_story = narrative.get("exit_story", "")
        role = job.get("title", "the position")
        company = job.get("company", "your company")

        cover = (
            f"Dear Hiring Manager,\n\n"
            f"I am writing to express my strong interest in the {role} position at {company}. "
        )

        if headline:
            cover += f"As a {headline.lower()}, "

        if exit_story:
            cover += f"{exit_story} "

        if superpowers:
            cover += f"My key strengths include: {', '.join(superpowers[:3]).lower()}. "

        cover += (
            f"\n\nI believe my experience and skills make me a strong fit for this role, "
            f"and I would welcome the opportunity to discuss how I can contribute to {company}'s success.\n\n"
            f"Best regards,\n{name}"
        )

        return cover

    async def auto_apply(
        self,
        keywords: list[str] | None = None,
        location: str = "",
        max_jobs: int = 0,
        dry_run: bool = False,
    ) -> list[dict]:
        if not keywords:
            keywords = self.profile.get("target_roles", {}).get("primary", [])

        if not max_jobs:
            max_jobs = self.profile.get("search_preferences", {}).get("max_jobs_per_search", 50)

        all_jobs: list[dict] = []

        for keyword in keywords:
            search_location = location or ", ".join(
                self.profile.get("location", {}).get("preferred_cities", [])[:2]
            )
            jobs = await self.search_jobs(keyword, search_location)
            all_jobs.extend(jobs)

        seen_urls = set()
        unique_jobs = []
        for job in all_jobs:
            url = job.get("url", "")
            if url and url not in seen_urls:
                seen_urls.add(url)
                unique_jobs.append(job)
        all_jobs = unique_jobs

        log_info(f"Total unique jobs found: {len(all_jobs)}")

        filtered_jobs = self._filter_jobs(all_jobs)
        log_info(f"Jobs after filtering: {len(filtered_jobs)}")

        if dry_run:
            log_info("DRY RUN - Showing jobs without applying:")
            for i, job in enumerate(filtered_jobs[:max_jobs], 1):
                log_info(
                    f"  {i}. {job['company']} | {job['title']} | {job['location']} | {job['salary']}"
                )
            return filtered_jobs[:max_jobs]

        results = []
        for job in filtered_jobs[:max_jobs]:
            if self.session_applied >= self.max_per_day:
                log_warning(f"Daily application limit reached ({self.max_per_day})")
                break

            result = await self.apply_to_job(job)
            results.append(result)

        successful = sum(1 for r in results if r["status"] == "applied")
        log_success(f"Session complete. Applied to {successful} jobs out of {len(results)} attempts.")

        return results

    def _filter_jobs(self, jobs: list[dict]) -> list[dict]:
        target = self.profile.get("target_roles", {})
        positive_kw = [k.lower() for k in target.get("keywords_positive", [])]
        negative_kw = [k.lower() for k in target.get("keywords_negative", [])]
        seniority = [s.lower() for s in target.get("seniority", [])]
        preferred_cities = [c.lower() for c in self.profile.get("location", {}).get("preferred_cities", [])]
        min_ctc = extract_salary_lakhs(self.profile.get("compensation", {}).get("minimum_ctc", ""))

        filtered = []
        for job in jobs:
            title_lower = job.get("title", "").lower()
            tags_lower = " ".join(job.get("tags", [])).lower()
            desc_lower = job.get("description", "").lower()
            combined = f"{title_lower} {tags_lower} {desc_lower}"

            has_negative = any(nk in combined for nk in negative_kw)
            if has_negative:
                continue

            location_lower = job.get("location", "").lower()
            if preferred_cities and location_lower:
                location_match = any(city in location_lower for city in preferred_cities)
                if not location_match and "remote" not in location_lower:
                    if self.profile.get("location", {}).get("remote_preference") != "remote_first":
                        continue

            has_positive = any(pk in combined for pk in positive_kw) if positive_kw else True
            has_seniority = any(s in title_lower for s in seniority) if seniority else True

            if not has_positive and not has_seniority:
                continue

            if min_ctc > 0:
                salary_lakhs = extract_salary_lakhs(job.get("salary", ""))
                if 0 < salary_lakhs < min_ctc:
                    continue

            filtered.append(job)

        return filtered

    async def update_profile(self) -> bool:
        log_step("Updating Naukri profile via resume upload...")

        resume_path = self.profile.get("resume_path", "")
        if not resume_path:
            log_error("'resume_path' not set in config/profile.yaml")
            return False

        from pathlib import Path as _Path
        if not _Path(resume_path).exists():
            log_error(f"Resume file not found: {resume_path}")
            return False

        try:
            await self.page.goto(
                f"{self.NAUKRI_BASE}/mnjuser/profile",
                wait_until="domcontentloaded",
            )
            await human_delay(4, 6)

            success = False

            file_inputs = await self.page.locator("input[type='file']").all()
            if file_inputs:
                try:
                    await file_inputs[0].set_input_files(resume_path)
                    await human_delay(3, 5)
                    log_info("Resume set via file input")
                    success = True
                except Exception:
                    pass

            if not success:
                trigger_selectors = [
                    "text=Update resume",
                    "text=Upload resume",
                    "[class*='resumeUpload']",
                    "[class*='resume-upload']",
                    "label[for*='resume']",
                    "input[value='Update resume']",
                ]
                for sel in trigger_selectors:
                    try:
                        el = self.page.locator(sel).first
                        if await el.is_visible(timeout=2000):
                            async with self.page.expect_file_chooser(timeout=5000) as fc_info:
                                await el.click()
                                fc = await fc_info.value
                                await fc.set_files(resume_path)
                            await human_delay(3, 5)
                            log_info("Resume uploaded via file chooser")
                            success = True
                            break
                    except Exception:
                        continue

            if not success:
                log_error("Automatic resume upload failed. Update manually at: https://www.naukri.com/mnjuser/profile")
                return False

            for save_sel in [
                "button:has-text('Save')",
                "button:has-text('Upload')",
                "button:has-text('Confirm')",
                "button:has-text('Done')",
            ]:
                try:
                    btn = self.page.locator(save_sel).first
                    if await btn.is_visible(timeout=3000):
                        await btn.click()
                        await human_delay(2, 3)
                        break
                except Exception:
                    continue

            log_success("Profile updated! Resume uploaded.")
            return True

        except Exception as e:
            log_error(f"Error updating profile: {e}")
            return False

    async def get_applied_jobs(self) -> list[dict]:
        log_step("Fetching applied jobs from Naukri...")

        try:
            await self.page.goto(
                f"{self.NAUKRI_BASE}/myapply/historypage",
                wait_until="domcontentloaded",
            )
            await human_delay(3, 5)

            await self.page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            await human_delay(2, 3)

            applied = []

            cards = await self.page.query_selector_all(
                '.jdTupleContainer, .ot__jdTupleContainer, [class*="jdTupleContainer"]'
            )

            for card in cards:
                try:
                    title_parts = []
                    title_els = await card.query_selector_all('a, [class*="title"], [class*="Title"]')
                    for el in title_els[:2]:
                        text = (await el.inner_text()).strip()
                        if text and len(text) > 5:
                            title_parts.append(text)
                    title = title_parts[0] if title_parts else ""

                    if not title:
                        all_text = (await card.inner_text()).strip()
                        lines = [l.strip() for l in all_text.split("\n") if l.strip()]
                        title = lines[0] if lines else ""

                    company_el = await card.query_selector(
                        '.comp-name, [class*="comp"], [class*="company"]'
                    )
                    company = (await company_el.inner_text()).strip() if company_el else ""

                    if not company:
                        all_text = (await card.inner_text()).strip()
                        lines = [l.strip() for l in all_text.split("\n") if l.strip()]
                        if len(lines) > 1:
                            company = lines[1]

                    status = "Applied"
                    status_el = await card.query_selector(
                        '.apply-status, .statusCont, [class*="status"]'
                    )
                    if status_el:
                        status_text = (await status_el.inner_text()).strip()
                        if "viewed" in status_text.lower():
                            status = "Viewed"
                        elif "rejected" in status_text.lower():
                            status = "Rejected"
                        elif "interview" in status_text.lower():
                            status = "Interview"
                        elif "applied" in status_text.lower():
                            status = "Applied"

                    if title:
                        applied.append({
                            "title": title[:80],
                            "company": company[:40],
                            "status": status,
                        })
                except Exception:
                    continue

            log_success(f"Found {len(applied)} applied jobs on Naukri")
            return applied

        except Exception as e:
            log_error(f"Error fetching applied jobs: {e}")
            return []

    def get_session_stats(self) -> dict:
        return {
            "date": self.session_date,
            "applied": self.session_applied,
            "max_per_day": self.max_per_day,
            "remaining": max(0, self.max_per_day - self.session_applied),
        }
