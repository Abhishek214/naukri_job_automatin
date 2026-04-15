"""
Naukri.com Automation Script
- Logs in to your account
- Updates profile with the latest resume
"""

import time
import os
import traceback
from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeoutError

# ─────────────────────────────────────────────
#  CONFIG — fill these in before running
# ─────────────────────────────────────────────
NAUKRI_EMAIL    = "dhyania314@gmail.com"
NAUKRI_PASSWORD = "Abhi@dhyani@sony@214"
RESUME_PATH     = r"/Users/abhishekdhyani/Desktop/Resume.pdf"   # absolute path to your resume
# ─────────────────────────────────────────────

# ══════════════════════════════════════════════
#  BROWSER HELPERS
# ══════════════════════════════════════════════

def login(page):
    """Log in to Naukri.com with robust selectors."""
    print("🔐 Logging in...")
    page.goto("https://www.naukri.com/nlogin/login", timeout=60000)
    time.sleep(2)

    # Accept cookies if prompted
    try:
        page.click("button:has-text('Accept')", timeout=3000)
    except PlaywrightTimeoutError:
        pass

    # Wait for the email field to appear
    email_filled = False
    for email_sel in [
        "input[placeholder*='Email']",
        "#usernameField",
        "input[type='email']",
        "input[name='username']"
    ]:
        try:
            page.wait_for_selector(email_sel, timeout=5000)
            page.fill(email_sel, NAUKRI_EMAIL)
            email_filled = True
            break
        except Exception:
            continue

    if not email_filled:
        print("⚠️  Could not find email field. Fill it manually in the browser.")
        input("   Press Enter once you've typed your email...")

    # Password field
    pass_filled = False
    for pass_sel in [
        "input[placeholder*='Password']",
        "#passwordField",
        "input[type='password']",
        "input[name='password']"
    ]:
        try:
            page.fill(pass_sel, NAUKRI_PASSWORD, timeout=5000)
            pass_filled = True
            break
        except Exception:
            continue

    if not pass_filled:
        print("⚠️  Could not find password field. Fill it manually.")
        input("   Press Enter once you've typed your password...")

    # Submit
    for submit_sel in [
        "button[type='submit']",
        "button:has-text('Login')",
        "button:has-text('Sign in')"
    ]:
        try:
            page.click(submit_sel, timeout=3000)
            break
        except Exception:
            continue

    # Wait for redirect away from login
    try:
        page.wait_for_url(lambda url: "login" not in url, timeout=20000)
        print("✅ Login successful!")
    except PlaywrightTimeoutError:
        if "login" in page.url:
            print("⚠️  OTP or CAPTCHA may be required. Complete it manually.")
            input("   Press Enter once you're logged in...")
        else:
            print("✅ Login successful!")


def update_resume(page):
    """Upload latest resume with multiple fallback strategies."""
    print("\n📄 Updating resume...")
    page.goto("https://www.naukri.com/mnjuser/profile", timeout=60000)
    time.sleep(4)  # let the profile page fully render

    success = False

    # Strategy 1: direct file input (no click needed)
    try:
        file_inputs = page.locator("input[type='file']").all()
        if file_inputs:
            file_inputs[0].set_input_files(RESUME_PATH)
            time.sleep(3)
            print("✅ Resume set via direct file input.")
            success = True
    except Exception:
        pass

    # Strategy 2: click trigger button, then file chooser
    if not success:
        trigger_sels = [
            "text=Update resume",
            "text=Upload resume",
            "[class*='resumeUpload']",
            "[class*='resume-upload']",
            "label[for*='resume']",
            "button:has-text('Update')"
        ]
        for sel in trigger_sels:
            try:
                page.click(sel, timeout=3000)
                time.sleep(1)
                with page.expect_file_chooser(timeout=5000) as fc_info:
                    page.locator("input[type='file']").first.click()
                    fc_info.value.set_files(RESUME_PATH)
                time.sleep(3)
                print("✅ Resume uploaded via file chooser.")
                success = True
                break
            except Exception:
                continue

    if not success:
        print("⚠️  Automatic resume upload failed.")
        print("   Please update manually at: https://www.naukri.com/mnjuser/profile")
        return

    # Confirm/Save
    for save_sel in [
        "button:has-text('Save')",
        "button:has-text('Upload')",
        "button:has-text('Confirm')",
        "button:has-text('Done')"
    ]:
        try:
            btn = page.locator(save_sel).first
            if btn.is_visible(timeout=3000):
                btn.click()
                time.sleep(2)
                break
        except Exception:
            continue

    print("✅ Resume update complete!")

# ══════════════════════════════════════════════
#  MAIN FLOW
# ══════════════════════════════════════════════

def run():
    resume_exists = os.path.exists(RESUME_PATH)
    if not resume_exists:
        print(f"⚠️  Resume not found at '{RESUME_PATH}'. Update RESUME_PATH in the CONFIG section.")
        return

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False, slow_mo=30)
        context = browser.new_context(viewport={"width": 1280, "height": 800})
        page = context.new_page()

        try:
            # Step 1: Login
            login(page)

            # Step 2: Update Resume
            update_resume(page)

            print("\n" + "=" * 55)
            print("🎉  Naukri Resume Update Complete!")
            print("=" * 55)

        except KeyboardInterrupt:
            print("\n⛔ Cancelled by user.")
        except Exception as e:
            print(f"\n❌ Fatal error: {e}")
            traceback.print_exc()
        finally:
            input("\nPress Enter to close browser...")
            browser.close()

if __name__ == "__main__":
    run()