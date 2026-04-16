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
            await human_delay(4, 6)

            await self._handle_application_form(job)

            try:
                await self.page.wait_for_load_state("domcontentloaded", timeout=10000)
            except Exception:
                pass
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

    async def _wait_for_screening_chat(self, timeout: int = 20) -> bool:
        selectors = [
            '._chatBotContainer',
            '.chatbot_Drawer',
            'div[class*="chatbot_MessageContainer"]',
            'div.textArea[contenteditable]',
            'input.ssrc__radio',
            '.singleselect-radiobutton-container',
            'div.chatbot_DrawerContentWrapper',
        ]
        for selector in selectors:
            try:
                await self.page.wait_for_selector(
                    selector,
                    state="visible",
                    timeout=timeout * 1000,
                )
                log_info(f"Screening chat element found: {selector}")
                return True
            except Exception:
                continue

        chat_check = await self.page.evaluate("""() => {
            const checks = [
                '._chatBotContainer',
                '.chatbot_Drawer',
                'div[class*="chatbot_MessageContainer"]',
                'div.textArea[contenteditable]',
                'input.ssrc__radio',
                '.singleselect-radiobutton-container'
            ];
            for (const sel of checks) {
                try {
                    if (document.querySelector(sel)) return sel;
                } catch(e) {}
            }
            return null;
        }""")
        if chat_check:
            log_info(f"Screening chat found via JS evaluate: {chat_check}")
            return True

        return False

    async def _get_current_chat_question(self) -> str:
        for wait_attempt in range(3):
            result = await self.page.evaluate("""() => {
                const listItems = document.querySelectorAll('li.chatbot_ListItem');
                let lastBotQuestion = '';
                for (let i = listItems.length - 1; i >= 0; i--) {
                    const li = listItems[i];
                    if (li.classList.contains('botItem')) {
                        const msgDiv = li.querySelector('div.botMsg');
                        if (msgDiv) {
                            const text = msgDiv.innerText.trim();
                            if (text.length > 5 && !text.includes('Kindly answer all')) {
                                lastBotQuestion = text;
                                break;
                            }
                        }
                    }
                }

                const hasTextInput = (() => {
                    const input = document.querySelector('div.textArea[contenteditable="true"], div.textArea[contenteditable=""]');
                    if (!input) return false;
                    const rect = input.getBoundingClientRect();
                    return rect.width > 0 && rect.height > 0;
                })();

                const hasRadio = document.querySelectorAll('input.ssrc__radio').length > 0;

                if (lastBotQuestion && (hasTextInput || hasRadio)) {
                    return lastBotQuestion;
                }
                return '';
            }""")
            if result:
                return result
            await human_delay(1, 2)
        return ''

    async def _has_active_text_input(self) -> bool:
        return await self.page.evaluate("""() => {
            const input = document.querySelector('div.textArea[contenteditable="true"], div.textArea[contenteditable=""]');
            if (!input) return false;
            const rect = input.getBoundingClientRect();
            return rect.width > 0 && rect.height > 0;
        }""")

    async def _has_active_radio_options(self) -> bool:
        return await self.page.evaluate("""() => {
            const radios = document.querySelectorAll('input.ssrc__radio');
            return radios.length > 0;
        }""")

    async def _get_radio_options(self) -> list[dict]:
        return await self.page.evaluate("""() => {
            const radios = document.querySelectorAll('input.ssrc__radio');
            return Array.from(radios).map(r => {
                const container = r.closest('.ssrc__radio-btn-container');
                const label = container ? container.innerText.trim() : '';
                return {
                    id: r.id || '',
                    name: r.name || '',
                    value: r.value || '',
                    label: label
                };
            });
        }""")

    async def _answer_chat_text_question(self, question_text: str, screening: dict, compensation: dict) -> bool:
        answer = self._resolve_screening_answer(question_text, screening, compensation)
        if not answer:
            log_warning(f"No answer resolved for chat question: '{question_text[:80]}'")
            return False

        try:
            input_box = self.page.locator('div.textArea').first
            await input_box.click()
            await human_delay(0.3, 0.6)
            await input_box.type(answer, delay=random.randint(40, 80))
            await human_delay(0.5, 1.0)

            save_clicked = False
            save_selectors = [
                'div.sendMsgbtn_container',
                'div.sendMsg',
                'div.send',
                '.chatbot_SendMessageContainer:not(.d-none) div.sendMsg',
                '.chatbot_SendMessageContainer div.send',
            ]
            for sel in save_selectors:
                try:
                    btn = await self.page.query_selector(sel)
                    if btn:
                        is_visible = await btn.is_visible(timeout=1000)
                        if is_visible:
                            btn_text = (await btn.inner_text()).strip()
                            if btn_text.lower() in ('save', 'submit', 'send', 'apply', 'continue', 'next'):
                                await btn.click()
                                save_clicked = True
                                log_info(f"Text answer: clicked Save via '{sel}'")
                                break
                except Exception:
                    continue

            if not save_clicked:
                await self.page.keyboard.press('Enter')
                log_info("Text answer: pressed Enter (no Save button)")

            await human_delay(2, 3)
            log_info(f"Chat answered (text): '{question_text[:50]}' -> '{answer}'")
            return True
        except Exception as e:
            log_warning(f"Failed to answer chat text question: {e}")
            return False

    async def _answer_chat_radio_question(self, question_text: str, radio_options: list[dict], screening: dict) -> bool:
        best_match = self._resolve_radio_answer(question_text, radio_options, screening)
        if not best_match:
            log_warning(f"No radio match for question: '{question_text[:80]}' options={[r.get('value','')[:30] for r in radio_options[:5]]}")
            return False

        target_value = best_match.get('value', '')
        target_id = best_match.get('id', '')

        try:
            await self.page.evaluate("""([targetId, targetValue]) => {
                const containers = document.querySelectorAll('.ssrc__radio-btn-container');
                for (const c of containers) {
                    const radio = c.querySelector('input.ssrc__radio');
                    if (radio && (radio.id === targetId || radio.value === targetValue)) {
                        c.click();
                        radio.click();
                        radio.checked = true;
                        radio.dispatchEvent(new Event('change', { bubbles: true }));
                        return;
                    }
                }
                if (targetId) {
                    const radio = document.getElementById(targetId);
                    if (radio) {
                        radio.checked = true;
                        radio.click();
                        radio.dispatchEvent(new Event('change', { bubbles: true }));
                    }
                }
            }""", [target_id, target_value])

            await human_delay(0.5, 1.0)

            save_clicked = False
            save_selectors = [
                'div.sendMsgbtn_container',
                'div.sendMsg',
                'div.send',
                '.chatbot_SendMessageContainer:not(.d-none) div.sendMsg',
                '.chatbot_SendMessageContainer div.send',
            ]
            for sel in save_selectors:
                try:
                    btn = await self.page.query_selector(sel)
                    if btn:
                        is_visible = await btn.is_visible(timeout=1000)
                        if is_visible:
                            btn_text = (await btn.inner_text()).strip()
                            if btn_text.lower() in ('save', 'submit', 'send', 'apply', 'continue', 'next'):
                                await btn.click()
                                save_clicked = True
                                log_info(f"Clicked chat Save button via '{sel}' (text='{btn_text}')")
                                break
                except Exception:
                    continue

            if not save_clicked:
                try:
                    save_btn = self.page.locator('div.sendMsgbtn_container, div.sendMsg').first
                    if await save_btn.is_visible(timeout=2000):
                        await save_btn.click()
                        save_clicked = True
                        log_info("Clicked chat Save button via locator")
                except Exception:
                    pass

            if not save_clicked:
                log_warning("No Save/Submit button found after radio selection")

            await human_delay(2, 3)
            log_info(f"Chat answered (radio): '{question_text[:50]}' -> '{target_value[:30]}'")
            return True

        except Exception as e:
            log_warning(f"Failed to answer chat radio question: {e}")
            return False

    def _resolve_screening_answer(self, question_text: str, screening: dict, compensation: dict) -> str | None:
        qt = question_text.lower()

        if 'fresher' in qt and ('experienced' in qt or 'experience' in qt):
            exp = screening.get('total_experience_years', 4)
            return 'experienced' if exp > 0 else 'fresher'

        if qt.strip().endswith('?'):
            yes_no_questions = {
                'relocate': screening.get('willing_to_relocate', True),
                'night shift': screening.get('comfortable_night_shifts', False),
                'rotational shift': screening.get('comfortable_rotational_shifts', True),
                'gap': screening.get('has_gap', False),
                'passport': screening.get('passport_valid', True),
                'work from office': True,
                'work from home': True,
                'remote': True,
                'hybrid': True,
                'f2f': True,
                'face to face': True,
                'c2h': True,
                'contract': True,
                'onsite': True,
            }
            for kw, answer in yes_no_questions.items():
                if kw in qt:
                    return 'Yes' if answer else 'No'

        answer_map = {
            'total_experience': str(screening.get('total_experience_years', 4)),
            'relevant_experience': str(screening.get('total_experience_years', 4)),
            'notice_period': screening.get('notice_period', '30 Days'),
            'current_ctc': compensation.get('current_ctc', screening.get('current_ctc', '20 LPA')),
            'expected_ctc': compensation.get('expected_ctc', screening.get('expected_ctc', '25-40 LPA')),
            'current_location': screening.get('current_location', 'Faridabad'),
            'highest_education': screening.get('highest_education', 'B.Tech'),
            'education_type': screening.get('education_type', 'Full Time'),
            'team_size_managed': str(screening.get('team_size_managed', 5)),
        }

        field_id = self._identify_field(qt)
        if field_id and field_id in answer_map:
            return answer_map[field_id]

        bool_answer_map = {
            'willing_to_relocate': screening.get('willing_to_relocate', True),
            'comfortable_night_shifts': screening.get('comfortable_night_shifts', False),
            'comfortable_rotational_shifts': screening.get('comfortable_rotational_shifts', True),
            'has_gap': screening.get('has_gap', False),
            'passport_valid': screening.get('passport_valid', True),
        }
        if field_id and field_id in bool_answer_map:
            return 'Yes' if bool_answer_map[field_id] else 'No'

        skills = screening.get('skills_experience', {})
        if skills:
            for skill_name, years in skills.items():
                patterns = [
                    skill_name.lower(),
                    skill_name.lower().replace(' ', ''),
                    skill_name.lower().replace(' ', '-'),
                    skill_name.lower().split()[0] if ' ' in skill_name else skill_name.lower(),
                ]
                if any(p in qt for p in patterns):
                    if 'experience' in qt or 'year' in qt or 'how many' in qt:
                        return str(years)
                    if 'worked' in qt or 'familiar' in qt or 'know' in qt or 'do you' in qt:
                        return 'Yes' if years > 0 else 'No'

        if 'experience' in qt and ('year' in qt or 'how many' in qt):
            return str(screening.get('total_experience_years', 4))

        if 'ctc' in qt or 'salary' in qt or 'compensation' in qt or 'lacs' in qt or 'lpa' in qt:
            if 'current' in qt or 'present' in qt or 'existing' in qt:
                return compensation.get('current_ctc', screening.get('current_ctc', '20 LPA'))
            if 'expected' in qt or 'desired' in qt:
                return compensation.get('expected_ctc', screening.get('expected_ctc', '25-40 LPA'))

        if 'notice' in qt and ('period' in qt or 'month' in qt or 'day' in qt):
            return screening.get('notice_period', '30 Days')

        if 'location' in qt or 'city' in qt:
            return screening.get('current_location', 'Faridabad')

        if 'education' in qt or 'qualification' in qt or 'degree' in qt:
            return screening.get('highest_education', 'B.Tech')

        if 'employment' in qt and 'status' in qt:
            return screening.get('employment_status', 'Serving Notice')

        if 'domain' in qt or 'industry' in qt:
            industries = screening.get('industries_worked', [])
            if industries:
                return industries[0]

        candidate = self.profile.get('candidate', {})
        if 'mobile' in qt or 'phone' in qt or 'number' in qt:
            phone = candidate.get('phone', '')
            if phone:
                digits = re.sub(r'[^\d+]', '', phone)
                return digits

        if 'email' in qt or 'mail' in qt:
            email = candidate.get('email', '')
            if email:
                return email

        if 'name' in qt and ('your' in qt or 'full' in qt):
            name = candidate.get('full_name', '')
            if name:
                return name

        return None

    def _resolve_radio_answer(self, question_text: str, radio_options: list[dict], screening: dict) -> dict | None:
        qt = question_text.lower()

        skills = screening.get('skills_experience', {})
        if skills:
            for skill_name, years in skills.items():
                patterns = [
                    skill_name.lower(),
                    skill_name.lower().replace(' ', ''),
                    skill_name.lower().replace(' ', '-'),
                ]
                if any(p in qt for p in patterns):
                    return self._find_best_skill_radio(radio_options, skill_name, skills)

        skill_keywords = ['technical competency', 'skill', 'technology', 'stack', 'domain', 'expertise', 'specialization']
        if any(kw in qt for kw in skill_keywords):
            return self._find_best_skill_radio(radio_options, '', skills)

        bool_map = {
            'willing_to_relocate': screening.get('willing_to_relocate', True),
            'comfortable_night_shifts': screening.get('comfortable_night_shifts', False),
            'comfortable_rotational_shifts': screening.get('comfortable_rotational_shifts', True),
            'has_gap': screening.get('has_gap', False),
            'passport_valid': screening.get('passport_valid', True),
        }
        field_id = self._identify_field(qt)
        if field_id and field_id in bool_map:
            target = 'yes' if bool_map[field_id] else 'no'
            for opt in radio_options:
                val_lower = opt.get('value', '').lower()
                lbl_lower = opt.get('label', '').lower()
                if val_lower == target or target in lbl_lower:
                    return opt

        return radio_options[0] if radio_options else None

    def _find_best_skill_radio(self, radio_options: list[dict], skill_name: str, skills: dict) -> dict | None:
        if not skills:
            return radio_options[0] if radio_options else None

        best_option = None
        best_score = -1

        for opt in radio_options:
            opt_text = opt.get('value', '').lower() + ' ' + opt.get('label', '').lower()
            score = 0
            for sname, syears in skills.items():
                s_lower = sname.lower()
                s_nospace = s_lower.replace(' ', '')
                if s_lower in opt_text or s_nospace in opt_text.replace(' ', ''):
                    score += syears
            if score > best_score:
                best_score = score
                best_option = opt

        return best_option

    async def _handle_application_form(self, job: dict):
        try:
            await self.page.wait_for_load_state("domcontentloaded", timeout=15000)
            await human_delay(1, 2)

            screening = self.profile.get("screening_answers", {})
            compensation = self.profile.get("compensation", {})
            if not screening:
                log_warning("No screening answers found in config")
                screening = {}

            has_chat = await self._wait_for_screening_chat(timeout=10)
            if has_chat:
                log_info("Screening chatbot detected - starting sequential Q&A")
                filled_count = await self._handle_screening_chat(screening, compensation)
                log_info(f"Screening chat: answered {filled_count} questions")
            else:
                log_info("No screening chatbot found, trying traditional form fill")
                filled_count = await self._handle_traditional_form(screening, compensation)
                log_info(f"Traditional form: filled {filled_count} fields")

            if await self._fill_cover_letter(job):
                pass

            await self._submit_form()

        except Exception as e:
            log_error(f"Error handling application form: {e}")
            try:
                ts = datetime.now().strftime("%Y%m%d_%H%M%S")
                path = f"debug_form_error_{ts}.png"
                await self.page.screenshot(path=path, full_page=True)
                log_info(f"Screenshot saved as {path}")
            except Exception:
                pass
            try:
                submit_btn = self.page.locator('button:has-text("Submit"), input[type="submit"]')
                if await submit_btn.first.is_visible(timeout=2000):
                    await submit_btn.first.click()
                    log_info("Final form submission attempt after error")
            except Exception:
                pass

    async def _handle_screening_chat(self, screening: dict, compensation: dict) -> int:
        filled_count = 0
        max_questions = 20
        last_question = ""
        stale_count = 0

        for q_num in range(max_questions):
            await human_delay(2, 3)

            question_text = await self._get_current_chat_question()
            if not question_text:
                log_info("No more chat questions found")
                break

            if question_text == last_question:
                stale_count += 1
                if stale_count >= 3:
                    log_warning(f"Same question repeated 3 times: '{question_text[:50]}' - skipping")
                    break
                log_warning(f"Same question repeated (attempt {stale_count}), retrying...")
                await human_delay(2, 3)
            else:
                stale_count = 0

            last_question = question_text
            log_info(f"Chat Q{q_num + 1}: {question_text[:80]}")

            has_text = await self._has_active_text_input()
            has_radio = await self._has_active_radio_options()

            if has_radio:
                radio_options = await self._get_radio_options()
                log_info(f"  Radio options: {[r.get('value','')[:25] for r in radio_options[:5]]}")
                success = await self._answer_chat_radio_question(question_text, radio_options, screening)
                if success:
                    filled_count += 1
                else:
                    log_warning(f"  Could not answer radio Q{q_num + 1}")
            elif has_text:
                success = await self._answer_chat_text_question(question_text, screening, compensation)
                if success:
                    filled_count += 1
                else:
                    log_warning(f"  Could not answer text Q{q_num + 1}")
            else:
                log_warning(f"  No input method found for Q{q_num + 1}")

            await human_delay(3, 5)

            if not question_text:
                break

        return filled_count

    async def _handle_traditional_form(self, screening: dict, compensation: dict) -> int:
        form_elements = []
        for attempt in range(3):
            delay = 2 + attempt * 2
            if attempt > 0:
                log_info(f"Retry {attempt + 1}/3: waiting {delay}s for form elements...")
                await human_delay(delay, delay + 1)

            await human_delay(2, 3)
            form_elements = await self._collect_form_elements()
            if form_elements:
                break
            log_warning(f"Attempt {attempt + 1}/3: No form elements found")

        if not form_elements:
            log_warning("No form elements found after all retries")
            return 0

        log_info(f"Found {len(form_elements)} form elements for processing")
        filled_count = 0
        unfilled_elements = []

        radio_groups: dict[str, list] = {}
        multi_select_groups: list[dict] = []
        for elem in form_elements:
            info = elem['info']
            if info.get('type') == 'radio':
                group_name = info.get('name', '') or info.get('id', '')
                if group_name:
                    radio_groups.setdefault(group_name, []).append(elem)
            if info.get('isMultiSelect'):
                group_key = info.get('name', '') or info.get('id', '') or f"multi_{len(multi_select_groups)}"
                multi_select_groups.append({'key': group_key, 'element': elem['element'], 'info': info})

        for elem in form_elements:
            el = elem['element']
            info = elem['info']
            field_id = info.get('id', '').lower()
            field_name = info.get('name', '').lower()
            field_placeholder = info.get('placeholder', '').lower()
            field_label = info.get('text', '').lower()
            field_class = info.get('className', '').lower()
            field_tag = info.get('tag', '').lower()
            field_type = info.get('type', '').lower()
            field_text_combined = f"{field_id} {field_name} {field_placeholder} {field_label} {field_class} {info.get('questionText', '').lower()}"

            if field_type == 'radio':
                continue
            if info.get('isMultiSelect') and not info.get('multiple'):
                continue

            if field_type == 'contenteditable':
                if await self._fill_contenteditable_field(el, info, field_text_combined, screening, compensation):
                    filled_count += 1
                else:
                    unfilled_elements.append({'type': 'contenteditable', 'text': field_text_combined[:100]})
                continue

            if field_tag == 'select' and not info.get('multiple'):
                if await self._fill_select_field(el, info, field_text_combined, screening, compensation):
                    filled_count += 1
                else:
                    unfilled_elements.append({'type': 'select', 'text': field_text_combined[:100]})
                continue

            if field_tag == 'select' and info.get('multiple'):
                if await self._fill_multiselect_field(el, info, field_text_combined, screening, compensation):
                    filled_count += 1
                else:
                    unfilled_elements.append({'type': 'multiselect', 'text': field_text_combined[:100]})
                continue

            if info.get('customDropdown') and info.get('dropdownOptions'):
                if await self._fill_custom_dropdown(el, info, field_text_combined, screening, compensation):
                    filled_count += 1
                else:
                    unfilled_elements.append({'type': 'custom_dropdown', 'text': field_text_combined[:100]})
                continue

            if field_type == 'checkbox':
                if await self._fill_checkbox_field(el, info, field_text_combined, screening):
                    filled_count += 1
                else:
                    unfilled_elements.append({'type': 'checkbox', 'text': field_text_combined[:100]})
                continue

            if field_type in ('text', 'number', 'tel', 'email'):
                if await self._fill_text_field(el, info, field_text_combined, screening, compensation):
                    filled_count += 1
                else:
                    unfilled_elements.append({'type': 'text', 'text': field_text_combined[:100]})
                continue

        for group_name, radio_elems in radio_groups.items():
            if await self._fill_radio_group(radio_elems, screening, compensation):
                filled_count += 1
            else:
                unfilled_elements.append({'type': 'radio_group', 'name': group_name})

        for msg in multi_select_groups:
            if await self._fill_multiselect_group(msg, screening):
                filled_count += 1
            else:
                unfilled_elements.append({'type': 'multiselect_group', 'key': msg['key']})

        if unfilled_elements:
            log_warning(f"Could not fill {len(unfilled_elements)} elements:")
            for uf in unfilled_elements:
                detail = f"type={uf['type']}"
                if uf.get('text'):
                    detail += f" text='{uf['text'][:50]}'"
                log_warning(f"  - {detail}")

        return filled_count

    async def _collect_form_elements(self) -> list[dict]:
        filtered_inputs = await self.page.query_selector_all(
            "input, select, textarea, [contenteditable='true'], [contenteditable=''], div.textArea"
        )

        form_elements = []
        for inp in filtered_inputs:
            try:
                if not await inp.is_visible(timeout=1000):
                    continue
                info = await inp.evaluate("""el => {
                    const tag = el.tagName.toLowerCase();
                    const isContentEditable = el.contentEditable === 'true' || el.contentEditable === '';
                    const type = (el.type || (isContentEditable ? 'contenteditable' : tag));
                    const name = el.name || '';
                    const id = el.id || '';
                    const placeholder = el.placeholder || '';
                    const className = (el.className || '').toString();
                    const multiple = el.multiple || false;

                    let labelText = '';
                    if (id) {
                        const label = document.querySelector('label[for="' + id + '"]');
                        if (label) labelText = label.innerText || '';
                    }
                    if (!labelText && name) {
                        const label = document.querySelector('label[for="' + name + '"]');
                        if (label) labelText = label.innerText || '';
                    }
                    if (!labelText) {
                        const parent = el.closest('div[class], section[class], li[class], fieldset');
                        if (parent) {
                            const lbl = parent.querySelector('label, legend, .label, .question, .field-label, [class*="label"], [class*="question"]');
                            if (lbl && lbl !== el) labelText = lbl.innerText || '';
                        }
                    }

                    let questionText = '';
                    let walkEl = el.parentElement;
                    for (let i = 0; i < 8 && walkEl; i++) {
                        const allText = walkEl.innerText || '';
                        const lines = allText.split('\\n').map(l => l.trim()).filter(l => l.length > 3 && l.length < 300);
                        if (lines.length >= 1 && lines.length <= 5) {
                            for (const line of lines) {
                                if (line.includes('?') || line.toLowerCase().includes('experience') ||
                                    line.toLowerCase().includes('notice') || line.toLowerCase().includes('ctc') ||
                                    line.toLowerCase().includes('relocate') || line.toLowerCase().includes('shift') ||
                                    line.toLowerCase().includes('education') || line.toLowerCase().includes('skill') ||
                                    line.toLowerCase().includes('location') || line.toLowerCase().includes('gap') ||
                                    line.toLowerCase().includes('passport') || line.toLowerCase().includes('team')) {
                                    questionText = line;
                                    break;
                                }
                            }
                            if (questionText) break;
                        }
                        walkEl = walkEl.parentElement;
                    }

                    let options = [];
                    if (tag === 'select') {
                        options = Array.from(el.options).map(o => ({
                            value: o.value,
                            text: o.text.trim()
                        }));
                    }

                    let isMultiSelect = false;
                    let multiSelectOptions = [];
                    if (tag === 'select' && el.multiple) {
                        isMultiSelect = true;
                        multiSelectOptions = options;
                    }
                    const parent = el.closest('div[class], section[class], li[class], fieldset, [role="group"]');
                    if (parent && !isMultiSelect) {
                        const checkboxes = parent.querySelectorAll('input[type="checkbox"]');
                        const visibleCheckboxes = Array.from(checkboxes).filter(cb => cb.offsetParent !== null || cb.type === 'checkbox');
                        if (visibleCheckboxes.length >= 2) {
                            isMultiSelect = true;
                            multiSelectOptions = Array.from(visibleCheckboxes).map(cb => {
                                const lbl = parent.querySelector('label[for="' + (cb.id || '') + '"]');
                                const parentDiv = cb.closest('label, div, li');
                                return {
                                    value: cb.value || cb.id || '',
                                    text: (lbl ? lbl.innerText : (parentDiv ? parentDiv.innerText : '')).trim().substring(0, 100),
                                    id: cb.id || '',
                                    checked: cb.checked
                                };
                            });
                        }
                    }

                    let customDropdown = false;
                    let dropdownOptions = [];
                    if (className.includes('dropdown') || className.includes('select') || className.includes('multiselect')) {
                        customDropdown = true;
                        const parent2 = el.closest('div[class]');
                        if (parent2) {
                            const items = parent2.querySelectorAll('[class*="option"], [class*="item"], [role="option"], [role="listbox"] > div, li[class*="option"]');
                            dropdownOptions = Array.from(items).map(item => ({
                                value: item.getAttribute('data-value') || item.getAttribute('value') || '',
                                text: (item.innerText || '').trim().substring(0, 100)
                            }));
                        }
                    }

                    return {
                        tag: tag,
                        type: type,
                        name: name,
                        id: id,
                        placeholder: placeholder,
                        className: className,
                        text: (labelText || '').substring(0, 200),
                        questionText: questionText.substring(0, 300),
                        options: options,
                        value: el.value || '',
                        isContentEditable: isContentEditable,
                        isMultiSelect: isMultiSelect,
                        multiSelectOptions: multiSelectOptions,
                        customDropdown: customDropdown,
                        dropdownOptions: dropdownOptions,
                        multiple: multiple
                    };
                }""")
                form_elements.append({'element': inp, 'info': info})
            except Exception:
                continue

        return form_elements

    def _identify_field(self, field_text: str) -> str | None:
        field_lower = field_text.lower()

        field_patterns = [
            ('notice_period', ['notice period', 'notice_period', 'noticeperiod']),
            ('current_ctc', ['current ctc', 'current_ctc', 'present ctc', 'current salary', 'present salary']),
            ('expected_ctc', ['expected ctc', 'expected_ctc', 'desired ctc', 'expected salary', 'desired salary']),
            ('current_location', ['current location', 'current_location', 'current city']),
            ('education_type', ['education type', 'course type', 'education mode', 'mode of education', 'education_type']),
            ('highest_education', ['highest education', 'highest qualification', 'education', 'degree', 'qualification']),
            ('willing_to_relocate', ['relocate', 'willing to relocate', 'relocation', 'willing_to_relocate']),
            ('comfortable_night_shifts', ['night shift', 'night_shift', 'comfortable night', 'willing to work night']),
            ('comfortable_rotational_shifts', ['rotational shift', 'rotational_shift', 'rotating shift']),
            ('has_gap', ['employment gap', 'gap year', 'career gap', 'gap in employment', 'has_gap']),
            ('passport_valid', ['passport', 'valid passport', 'passport_valid']),
            ('team_size_managed', ['team size', 'team managed', 'team_size']),
            ('total_experience', ['total experience', 'total_experience', 'years of experience', 'year of experience', 'overall experience']),
            ('relevant_experience', ['relevant experience', 'relevant_experience']),
        ]

        for field_id, patterns in field_patterns:
            for pattern in patterns:
                if pattern in field_lower:
                    neg_keywords = {
                        'total_experience': ['skill', 'notice', 'relevant'],
                        'relevant_experience': ['skill'],
                        'current_ctc': ['expected', 'desired'],
                        'highest_education': ['type', 'mode'],
                        'current_location': ['preferred', 'prefer'],
                    }
                    negs = neg_keywords.get(field_id, [])
                    if any(neg in field_lower for neg in negs):
                        continue
                    return field_id

        salary_kw = ['salary', 'ctc', 'compensation']
        if any(kw in field_lower for kw in salary_kw):
            if any(kw in field_lower for kw in ['current', 'present', 'existing']):
                return 'current_ctc'
            if any(kw in field_lower for kw in ['expected', 'desired']):
                return 'expected_ctc'

        location_kw = ['location', 'city']
        if any(kw in field_lower for kw in location_kw):
            if any(kw in field_lower for kw in ['preferred', 'prefer']):
                return 'preferred_location'
            return 'current_location'

        experience_kw = ['experience', 'exp year', 'years of exp']
        if any(kw in field_lower for kw in experience_kw):
            if any(kw in field_lower for kw in ['relevant']):
                return 'relevant_experience'
            if not any(kw in field_lower for kw in ['skill', 'notice']):
                return 'total_experience'

        return None

    def _find_option(self, options: list[dict], target: str, partial: bool = False) -> str | None:
        target_lower = target.lower().strip()
        for opt in options:
            opt_text = opt.get('text', '').lower().strip()
            opt_value = opt.get('value', '').lower().strip()
            if opt_text == target_lower or opt_value == target_lower:
                return opt.get('value') or opt.get('text')
        if partial:
            for opt in options:
                opt_text = opt.get('text', '').lower().strip()
                if target_lower in opt_text or opt_text in target_lower:
                    return opt.get('value') or opt.get('text')
            target_digits = re.sub(r'[^\d.]', '', target)
            if target_digits:
                for opt in options:
                    opt_digits = re.sub(r'[^\d.]', '', opt.get('text', ''))
                    if opt_digits == target_digits:
                        return opt.get('value') or opt.get('text')
        return None

    def _find_yes_no_option(self, options: list[dict], answer: bool) -> str | None:
        yes_labels = ['yes', 'ye', 'true', '1']
        no_labels = ['no', 'false', '0', 'none']
        target_labels = yes_labels if answer else no_labels
        for opt in options:
            opt_text = opt.get('text', '').lower().strip()
            if opt_text in target_labels:
                return opt.get('value') or opt.get('text')
        return None

    def _find_shift_option(self, options: list[dict], screening: dict) -> str | None:
        night = screening.get('comfortable_night_shifts', False)
        rotational = screening.get('comfortable_rotational_shifts', True)
        if night:
            preferred = ['night', 'night shift', 'any', 'all', 'flexible', 'rotational']
        elif rotational:
            preferred = ['rotational', 'day', 'general', 'flexible', 'any']
        else:
            preferred = ['day', 'day shift', 'general', 'morning', 'regular']
        for pref in preferred:
            for opt in options:
                opt_text = opt.get('text', '').lower().strip()
                if pref == opt_text or pref in opt_text:
                    return opt.get('value') or opt.get('text')
        return None

    async def _fill_select_field(self, el, info: dict, field_text: str, screening: dict, compensation: dict) -> bool:
        options = info.get('options', [])
        if not options:
            return False

        field_id = self._identify_field(field_text)
        if not field_id:
            return False

        value_map = {
            'notice_period': screening.get('notice_period', '30 Days'),
            'current_ctc': compensation.get('current_ctc', screening.get('current_ctc', '20 LPA')),
            'expected_ctc': compensation.get('expected_ctc', screening.get('expected_ctc', '25-40 LPA')),
            'current_location': screening.get('current_location', 'Faridabad'),
            'preferred_location': screening.get('current_location', 'Faridabad'),
            'education_type': screening.get('education_type', 'Full Time'),
            'highest_education': screening.get('highest_education', 'B.Tech'),
            'team_size_managed': str(screening.get('team_size_managed', 5)),
            'total_experience': str(screening.get('total_experience_years', 4)),
            'relevant_experience': str(screening.get('total_experience_years', 4)),
        }

        bool_map = {
            'willing_to_relocate': screening.get('willing_to_relocate', True),
            'comfortable_night_shifts': screening.get('comfortable_night_shifts', False),
            'comfortable_rotational_shifts': screening.get('comfortable_rotational_shifts', True),
            'has_gap': screening.get('has_gap', False),
            'passport_valid': screening.get('passport_valid', True),
        }

        try:
            if field_id in value_map:
                target_value = value_map[field_id]
                match = self._find_option(options, str(target_value), partial=True)
                if match:
                    await el.select_option(value=match)
                    await human_delay(0.5, 1.0)
                    log_info(f"Selected dropdown {field_id} with: {target_value}")
                    return True
                opt_texts = [o.get('text', '') for o in options]
                log_warning(f"No matching option for {field_id}={target_value} in {opt_texts}")
                return False

            if field_id in bool_map:
                answer = bool_map[field_id]
                if field_id in ('comfortable_night_shifts', 'comfortable_rotational_shifts'):
                    match = self._find_shift_option(options, screening)
                else:
                    match = self._find_yes_no_option(options, answer)
                if match:
                    await el.select_option(value=match)
                    await human_delay(0.5, 1.0)
                    log_info(f"Selected dropdown {field_id} with: {answer}")
                    return True
                return False
        except Exception as e:
            log_warning(f"Could not select dropdown {field_id}: {e}")
        return False

    async def _fill_text_field(self, el, info: dict, field_text: str, screening: dict, compensation: dict) -> bool:
        field_id = self._identify_field(field_text)

        value_map = {
            'notice_period': screening.get('notice_period', '30 Days'),
            'current_ctc': compensation.get('current_ctc', screening.get('current_ctc', '20 LPA')),
            'expected_ctc': compensation.get('expected_ctc', screening.get('expected_ctc', '25-40 LPA')),
            'current_location': screening.get('current_location', 'Faridabad'),
            'preferred_location': screening.get('current_location', 'Faridabad'),
            'education_type': screening.get('education_type', 'Full Time'),
            'highest_education': screening.get('highest_education', 'B.Tech'),
            'team_size_managed': str(screening.get('team_size_managed', 5)),
            'total_experience': str(screening.get('total_experience_years', 4)),
            'relevant_experience': str(screening.get('total_experience_years', 4)),
        }

        if field_id and field_id in value_map:
            try:
                await el.fill(value_map[field_id])
                await human_delay(0.5, 1.0)
                log_info(f"Filled text field {field_id} with: {value_map[field_id]}")
                return True
            except Exception as e:
                log_warning(f"Could not fill text field {field_id}: {e}")
                return False

        skills = screening.get('skills_experience', {})
        if skills:
            field_lower = field_text.lower()
            for skill_name, years in skills.items():
                patterns = [
                    skill_name.lower(),
                    skill_name.lower().replace(' ', ''),
                    skill_name.lower().replace(' ', '-'),
                    skill_name.lower().split()[0] if ' ' in skill_name else skill_name.lower(),
                ]
                if any(p in field_lower for p in patterns):
                    try:
                        await el.fill(str(years))
                        await human_delay(0.5, 1.0)
                        log_info(f"Filled skill field for {skill_name} with: {years} years")
                        return True
                    except Exception as e:
                        log_warning(f"Could not fill skill field for {skill_name}: {e}")
                        return False

        return False

    async def _fill_contenteditable_field(self, el, info: dict, field_text: str, screening: dict, compensation: dict) -> bool:
        field_id = self._identify_field(field_text)

        value_map = {
            'notice_period': screening.get('notice_period', '30 Days'),
            'current_ctc': compensation.get('current_ctc', screening.get('current_ctc', '20 LPA')),
            'expected_ctc': compensation.get('expected_ctc', screening.get('expected_ctc', '25-40 LPA')),
            'current_location': screening.get('current_location', 'Faridabad'),
            'preferred_location': screening.get('current_location', 'Faridabad'),
            'education_type': screening.get('education_type', 'Full Time'),
            'highest_education': screening.get('highest_education', 'B.Tech'),
            'team_size_managed': str(screening.get('team_size_managed', 5)),
            'total_experience': str(screening.get('total_experience_years', 4)),
            'relevant_experience': str(screening.get('total_experience_years', 4)),
        }

        if field_id and field_id in value_map:
            fill_value = value_map[field_id]
            try:
                await el.click()
                await human_delay(0.3, 0.5)
                await el.type(fill_value, delay=50)
                await human_delay(0.5, 1.0)
                log_info(f"Filled contenteditable {field_id} with: {fill_value}")
                return True
            except Exception as e:
                log_warning(f"Could not fill contenteditable {field_id}: {e}")
                return False

        skills = screening.get('skills_experience', {})
        if skills:
            field_lower = field_text.lower()
            for skill_name, years in skills.items():
                patterns = [
                    skill_name.lower(),
                    skill_name.lower().replace(' ', ''),
                    skill_name.lower().replace(' ', '-'),
                    skill_name.lower().split()[0] if ' ' in skill_name else skill_name.lower(),
                ]
                if any(p in field_lower for p in patterns):
                    try:
                        await el.click()
                        await human_delay(0.3, 0.5)
                        await el.type(str(years), delay=50)
                        await human_delay(0.5, 1.0)
                        log_info(f"Filled contenteditable skill {skill_name} with: {years} years")
                        return True
                    except Exception as e:
                        log_warning(f"Could not fill contenteditable skill {skill_name}: {e}")
                        return False

        return False

    async def _fill_checkbox_field(self, el, info: dict, field_text: str, screening: dict) -> bool:
        field_id = self._identify_field(field_text)

        checkbox_map = {
            'willing_to_relocate': screening.get('willing_to_relocate', True),
            'comfortable_night_shifts': screening.get('comfortable_night_shifts', False),
            'comfortable_rotational_shifts': screening.get('comfortable_rotational_shifts', True),
            'has_gap': screening.get('has_gap', False),
            'passport_valid': screening.get('passport_valid', True),
        }

        if field_id and field_id in checkbox_map:
            desired = checkbox_map[field_id]
            try:
                is_checked = await el.is_checked()
                if is_checked != desired:
                    await el.click()
                await human_delay(0.5, 1.0)
                log_info(f"Set checkbox {field_id} to: {desired}")
                return True
            except Exception as e:
                log_warning(f"Could not set checkbox {field_id}: {e}")
        return False

    async def _fill_multiselect_field(self, el, info: dict, field_text: str, screening: dict, compensation: dict) -> bool:
        options = info.get('options', [])
        if not options:
            return False

        field_id = self._identify_field(field_text)
        if not field_id:
            return False

        multi_value_map = {
            'notice_period': [screening.get('notice_period', '30 Days')],
            'current_location': [screening.get('current_location', 'Faridabad')],
            'preferred_location': screening.get('preferred_locations', [screening.get('current_location', 'Faridabad')]),
            'education_type': [screening.get('education_type', 'Full Time')],
            'highest_education': [screening.get('highest_education', 'B.Tech')],
        }

        if field_id not in multi_value_map:
            return False

        target_values = multi_value_map[field_id]
        values_to_select = []
        for target in target_values:
            match = self._find_option(options, str(target), partial=True)
            if match:
                values_to_select.append(match)

        if not values_to_select:
            log_warning(f"Multiselect {field_id}: no matching options found among {[o.get('text','') for o in options]}")
            return False

        try:
            await el.select_option(value=values_to_select)
            await human_delay(0.5, 1.0)
            log_info(f"Selected multiselect {field_id} with: {values_to_select}")
            return True
        except Exception as e:
            log_warning(f"Could not select multiselect {field_id}: {e}")
            return False

    async def _fill_multiselect_group(self, msg: dict, screening: dict) -> bool:
        info = msg['info']
        options = info.get('multiSelectOptions', [])
        if not options:
            return False

        field_text = f"{info.get('id', '').lower()} {info.get('name', '').lower()} {info.get('text', '').lower()} {info.get('questionText', '').lower()}"
        field_id = self._identify_field(field_text)

        bool_map = {
            'willing_to_relocate': screening.get('willing_to_relocate', True),
            'comfortable_night_shifts': screening.get('comfortable_night_shifts', False),
            'comfortable_rotational_shifts': screening.get('comfortable_rotational_shifts', True),
            'has_gap': screening.get('has_gap', False),
            'passport_valid': screening.get('passport_valid', True),
        }

        if field_id in bool_map:
            answer = bool_map[field_id]
            target_label = 'yes' if answer else 'no'
            for opt in options:
                opt_text = opt.get('text', '').lower().strip()
                if target_label in opt_text:
                    try:
                        checkbox = self.page.locator(f'#{opt.get("id", "")}').first
                        if await checkbox.is_visible(timeout=1000):
                            is_checked = await checkbox.is_checked()
                            if not is_checked:
                                await checkbox.click()
                            await human_delay(0.3, 0.5)
                            log_info(f"Checked multiselect option for {field_id}: {opt.get('text', '')}")
                            return True
                    except Exception:
                        continue
                    try:
                        label = self.page.locator(f'label[for="{opt.get("id", "")}"]').first
                        if await label.is_visible(timeout=1000):
                            await label.click()
                            await human_delay(0.3, 0.5)
                            log_info(f"Clicked multiselect label for {field_id}: {opt.get('text', '')}")
                            return True
                    except Exception:
                        continue
            log_warning(f"Multiselect group {field_id}: no matching option for answer={answer}")
            return False

        skills = screening.get('skills_experience', {})
        if skills and not field_id:
            for skill_name, years in skills.items():
                patterns = [
                    skill_name.lower(),
                    skill_name.lower().replace(' ', ''),
                    skill_name.lower().replace(' ', '-'),
                ]
                if any(p in field_text for p in patterns):
                    answer = years > 0
                    target_label = 'yes' if answer else 'no'
                    for opt in options:
                        opt_text = opt.get('text', '').lower().strip()
                        if target_label in opt_text:
                            try:
                                checkbox = self.page.locator(f'#{opt.get("id", "")}').first
                                if await checkbox.is_visible(timeout=1000):
                                    is_checked = await checkbox.is_checked()
                                    if not is_checked:
                                        await checkbox.click()
                                    await human_delay(0.3, 0.5)
                                    log_info(f"Checked skill multiselect for {skill_name}: {opt.get('text', '')}")
                                    return True
                            except Exception:
                                continue
                            try:
                                label = self.page.locator(f'label[for="{opt.get("id", "")}"]').first
                                if await label.is_visible(timeout=1000):
                                    await label.click()
                                    await human_delay(0.3, 0.5)
                                    log_info(f"Clicked skill multiselect label for {skill_name}: {opt.get('text', '')}")
                                    return True
                            except Exception:
                                continue

        return False

    async def _fill_custom_dropdown(self, el, info: dict, field_text: str, screening: dict, compensation: dict) -> bool:
        dropdown_options = info.get('dropdownOptions', [])
        if not dropdown_options:
            return False

        field_id = self._identify_field(field_text)
        if not field_id:
            return False

        value_map = {
            'notice_period': screening.get('notice_period', '30 Days'),
            'current_ctc': compensation.get('current_ctc', screening.get('current_ctc', '20 LPA')),
            'expected_ctc': compensation.get('expected_ctc', screening.get('expected_ctc', '25-40 LPA')),
            'current_location': screening.get('current_location', 'Faridabad'),
            'preferred_location': screening.get('current_location', 'Faridabad'),
            'education_type': screening.get('education_type', 'Full Time'),
            'highest_education': screening.get('highest_education', 'B.Tech'),
            'team_size_managed': str(screening.get('team_size_managed', 5)),
            'total_experience': str(screening.get('total_experience_years', 4)),
            'relevant_experience': str(screening.get('total_experience_years', 4)),
        }

        bool_map = {
            'willing_to_relocate': screening.get('willing_to_relocate', True),
            'comfortable_night_shifts': screening.get('comfortable_night_shifts', False),
            'comfortable_rotational_shifts': screening.get('comfortable_rotational_shifts', True),
            'has_gap': screening.get('has_gap', False),
            'passport_valid': screening.get('passport_valid', True),
        }

        target = None
        if field_id in value_map:
            target = str(value_map[field_id]).lower()
        elif field_id in bool_map:
            target = 'yes' if bool_map[field_id] else 'no'
        else:
            return False

        for opt in dropdown_options:
            opt_text = opt.get('text', '').lower().strip()
            opt_value = opt.get('value', '').lower().strip()
            if target in opt_text or target in opt_value or opt_text in target or opt_value in target:
                try:
                    await el.click()
                    await human_delay(0.5, 1.0)

                    if opt.get('value'):
                        option_el = self.page.locator(f'[data-value="{opt["value"]}"], [value="{opt["value"]}"]').first
                    else:
                        option_el = self.page.get_by_text(opt.get('text', ''), exact=True).first

                    try:
                        if await option_el.is_visible(timeout=2000):
                            await option_el.click()
                            await human_delay(0.5, 1.0)
                            log_info(f"Selected custom dropdown {field_id} with: {opt.get('text', '')}")
                            return True
                    except Exception:
                        pass

                    all_dropdown_items = await self.page.query_selector_all(
                        '[class*="option"], [class*="item"], [role="option"]'
                    )
                    for item in all_dropdown_items:
                        try:
                            if await item.is_visible(timeout=500):
                                item_text = (await item.inner_text()).strip().lower()
                                if target in item_text or item_text in target:
                                    await item.click()
                                    await human_delay(0.5, 1.0)
                                    log_info(f"Selected custom dropdown {field_id} via item search: {item_text}")
                                    return True
                        except Exception:
                            continue

                    log_warning(f"Custom dropdown {field_id}: opened but couldn't find option '{target}'")
                    return False
                except Exception as e:
                    log_warning(f"Custom dropdown {field_id} click failed: {e}")
                    continue

        log_warning(f"Custom dropdown {field_id}: no matching option for '{target}' in {[o.get('text','') for o in dropdown_options]}")
        return False

    async def _fill_radio_group(self, radio_elems: list[dict], screening: dict, compensation: dict) -> bool:
        if not radio_elems:
            return False

        first_info = radio_elems[0]['info']
        field_name = first_info.get('name', '').lower()
        field_id_attr = first_info.get('id', '').lower()

        group_text_parts = [field_name, field_id_attr]
        for elem in radio_elems:
            el = elem['element']
            try:
                parent_text = await el.evaluate("""el => {
                    const parent = el.closest('div[class], section[class], li[class], fieldset, [role="group"]');
                    if (parent) {
                        const lbl = parent.querySelector('label, legend, .label, .question, .field-label, [class*="label"], [class*="question"]');
                        if (lbl && lbl !== el) return lbl.innerText || '';
                    }
                    return '';
                }""")
                if parent_text:
                    group_text_parts.append(parent_text.lower())
            except Exception:
                pass

        question_text = await radio_elems[0]['element'].evaluate("""el => {
            let walkEl = el.parentElement;
            for (let i = 0; i < 10 && walkEl; i++) {
                const allText = walkEl.innerText || '';
                const lines = allText.split('\\n').map(l => l.trim()).filter(l => l.length > 5 && l.length < 300);
                for (const line of lines) {
                    if (line.includes('?') || line.toLowerCase().includes('experience') ||
                        line.toLowerCase().includes('notice') || line.toLowerCase().includes('ctc') ||
                        line.toLowerCase().includes('relocate') || line.toLowerCase().includes('shift') ||
                        line.toLowerCase().includes('education') || line.toLowerCase().includes('skill') ||
                        line.toLowerCase().includes('location') || line.toLowerCase().includes('gap') ||
                        line.toLowerCase().includes('passport') || line.toLowerCase().includes('team') ||
                        line.toLowerCase().includes('computer vision') || line.toLowerCase().includes('worked') ||
                        line.toLowerCase().includes('years') || line.toLowerCase().includes('salary')) {
                        return line.toLowerCase();
                    }
                }
                walkEl = walkEl.parentElement;
            }
            return '';
        }""")
        if question_text:
            group_text_parts.append(question_text)

        group_text = ' '.join(group_text_parts)
        field_id_result = self._identify_field(group_text)

        if not field_id_result:
            return False

        bool_map = {
            'willing_to_relocate': screening.get('willing_to_relocate', True),
            'comfortable_night_shifts': screening.get('comfortable_night_shifts', False),
            'comfortable_rotational_shifts': screening.get('comfortable_rotational_shifts', True),
            'has_gap': screening.get('has_gap', False),
            'passport_valid': screening.get('passport_valid', True),
        }

        if field_id_result in bool_map:
            answer = bool_map[field_id_result]
            return await self._click_radio_by_value(radio_elems, answer)

        value_map = {
            'notice_period': screening.get('notice_period', '30 Days'),
            'current_ctc': compensation.get('current_ctc', screening.get('current_ctc', '20 LPA')),
            'expected_ctc': compensation.get('expected_ctc', screening.get('expected_ctc', '25-40 LPA')),
            'current_location': screening.get('current_location', 'Faridabad'),
            'preferred_location': screening.get('current_location', 'Faridabad'),
            'education_type': screening.get('education_type', 'Full Time'),
            'highest_education': screening.get('highest_education', 'B.Tech'),
            'team_size_managed': str(screening.get('team_size_managed', 5)),
            'total_experience': str(screening.get('total_experience_years', 4)),
            'relevant_experience': str(screening.get('total_experience_years', 4)),
        }

        if field_id_result in value_map:
            target = value_map[field_id_result]
            return await self._click_radio_by_label(radio_elems, str(target))

        skills = screening.get('skills_experience', {})
        if skills:
            for skill_name, years in skills.items():
                patterns = [
                    skill_name.lower(),
                    skill_name.lower().replace(' ', ''),
                    skill_name.lower().replace(' ', '-'),
                ]
                if any(p in group_text for p in patterns):
                    answer = years > 0
                    log_info(f"Skill radio: {skill_name} -> {'Yes' if answer else 'No'}")
                    return await self._click_radio_by_value(radio_elems, answer)

        return False

    async def _click_radio_by_value(self, radio_elems: list[dict], answer: bool) -> bool:
        yes_labels = ['yes', 'ye', 'true', '1', 'yeah', 'yep']
        no_labels = ['no', 'false', '0', 'nope', 'none']
        target_labels = yes_labels if answer else no_labels

        for elem in radio_elems:
            el = elem['element']
            info = elem['info']
            val = info.get('value', '').lower().strip()
            elem_text = ''
            try:
                elem_text = await el.evaluate("""el => {
                    const parent = el.closest('label, div, li');
                    if (parent) return parent.innerText || '';
                    return el.value || '';
                }""")
            except Exception:
                pass

            combined = f"{val} {elem_text.lower()}"

            if any(t in combined for t in target_labels):
                try:
                    radio_id = info.get('id', '')
                    if radio_id:
                        label = self.page.locator(f'label[for="{radio_id}"]').first
                        if await label.is_visible(timeout=1000):
                            await label.click()
                            await human_delay(0.5, 1.0)
                            log_info(f"Clicked radio label for answer={answer}: id={radio_id}")
                            return True
                    await el.click(force=True)
                    await human_delay(0.5, 1.0)
                    log_info(f"Clicked radio for answer={answer}: value={val}")
                    return True
                except Exception as e:
                    log_warning(f"Could not click radio: {e}")
        return False

    async def _click_radio_by_label(self, radio_elems: list[dict], target: str) -> bool:
        target_lower = target.lower().strip()
        target_digits = re.sub(r'[^\d.]', '', target)

        for elem in radio_elems:
            el = elem['element']
            info = elem['info']
            val = info.get('value', '').lower().strip()
            elem_text = ''
            try:
                elem_text = await el.evaluate("""el => {
                    const parent = el.closest('label, div, li');
                    if (parent) return parent.innerText || '';
                    return el.value || '';
                }""")
            except Exception:
                pass

            combined = f"{val} {elem_text.lower()}"
            if target_lower in combined:
                try:
                    await el.click()
                    await human_delay(0.5, 1.0)
                    log_info(f"Clicked radio matching '{target}': value={val}")
                    return True
                except Exception as e:
                    log_warning(f"Could not click radio: {e}")

            if target_digits:
                opt_digits = re.sub(r'[^\d.]', '', combined)
                if opt_digits == target_digits:
                    try:
                        await el.click()
                        await human_delay(0.5, 1.0)
                        log_info(f"Clicked radio matching digits '{target_digits}': value={val}")
                        return True
                    except Exception as e:
                        log_warning(f"Could not click radio: {e}")

        for elem in radio_elems:
            el = elem['element']
            info = elem['info']
            val = info.get('value', '').lower().strip()
            if target_lower in val or val in target_lower:
                try:
                    await el.click()
                    await human_delay(0.5, 1.0)
                    log_info(f"Clicked radio partial match '{target}': value={val}")
                    return True
                except Exception as e:
                    log_warning(f"Could not click radio: {e}")
        return False

    async def _fill_cover_letter(self, job: dict) -> bool:
        cover_letter_selectors = [
            'textarea[name*="cover"]',
            'textarea[name*="message"]',
            'textarea[placeholder*="cover"]',
            'textarea[placeholder*="message"]',
            'textarea[id*="cover"]',
            'textarea[id*="message"]',
            'textarea[aria-label*="cover"]',
            'textarea[aria-label*="message"]',
        ]

        for selector in cover_letter_selectors:
            try:
                textarea = self.page.locator(selector).first
                if await textarea.is_visible(timeout=2000):
                    placeholder = await textarea.get_attribute('placeholder') or ''
                    aria_label = await textarea.get_attribute('aria-label') or ''
                    combined = f"{placeholder} {aria_label}".lower()
                    if 'cover' in combined or 'message' in combined:
                        cover_text = self._generate_cover_letter(job)
                        await textarea.fill(cover_text)
                        await human_delay(0.5, 1.0)
                        log_info("Cover letter filled")
                        return True
            except Exception:
                continue

        try:
            all_textareas = await self.page.query_selector_all('textarea')
            for ta in all_textareas:
                if await ta.is_visible(timeout=1000):
                    placeholder = await ta.get_attribute('placeholder') or ''
                    aria_label = await ta.get_attribute('aria-label') or ''
                    combined = f"{placeholder} {aria_label}".lower()
                    if 'cover' in combined or 'message' in combined:
                        cover_text = self._generate_cover_letter(job)
                        await ta.fill(cover_text)
                        await human_delay(0.5, 1.0)
                        log_info("Cover letter filled via fallback")
                        return True
        except Exception as e:
            log_warning(f"Cover letter fallback failed: {e}")
        return False

    async def _submit_form(self):
        screening_save_selectors = [
            'button:has-text("Save")',
            'button:has-text("Submit")',
            '[class*="ssrc"] button:has-text("Save")',
            '[class*="ssrc"] button:has-text("Submit")',
        ]
        for selector in screening_save_selectors:
            try:
                btn = self.page.locator(selector).first
                if await btn.is_visible(timeout=2000):
                    cls = await btn.get_attribute('class') or ''
                    if 'save-job-button' in cls:
                        continue
                    await random_mouse_move(self.page)
                    await btn.click()
                    await human_delay(2, 3)
                    log_info("Clicked screening form Save/Submit")
                    break
            except Exception:
                continue

        submit_selectors = [
            'button:has-text("Submit")',
            'button:has-text("Apply")',
            'button:has-text("Send")',
            'button:has-text("Continue")',
            'button:has-text("Save")',
            'input[type="submit"]',
            'button[type="submit"]',
            '.submit-btn',
            'button.submit',
            'button.primary',
            'button.btn-primary',
        ]

        for attempt in range(3):
            for selector in submit_selectors:
                try:
                    submit_btn = self.page.locator(selector).first
                    if await submit_btn.is_visible(timeout=2000):
                        cls = await submit_btn.get_attribute('class') or ''
                        if 'save-job-button' in cls:
                            continue
                        await random_mouse_move(self.page)
                        await submit_btn.click()
                        await human_delay(3, 5)
                        log_success("Form submitted successfully")
                        return
                except Exception:
                    continue
            await human_delay(2, 3)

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
