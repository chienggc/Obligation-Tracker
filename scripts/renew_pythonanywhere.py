import os
import sys
from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeoutError

# Credentials are loaded from GitHub Actions Secrets
USERNAME = os.environ.get("PA_USERNAME")
PASSWORD = os.environ.get("PA_PASSWORD")

LOGIN_URL = "https://www.pythonanywhere.com/login/?next=/"
WEBAPP_URL = "https://www.pythonanywhere.com/user/codecatalyst/webapps/"


def renew_pythonanywhere():

    if not USERNAME or not PASSWORD:
        raise RuntimeError("Missing PA_USERNAME or PA_PASSWORD environment variables")

    with sync_playwright() as p:

        browser = p.chromium.launch(headless=True)
        context = browser.new_context()
        page = context.new_page()

        try:
            print("Opening PythonAnywhere login page...")
            page.goto(LOGIN_URL, wait_until="domcontentloaded")

            print("Entering login credentials...")
            page.locator("#id_auth-username").fill(USERNAME)
            page.locator("#id_auth-password").fill(PASSWORD)

            print("Logging into PythonAnywhere...")
            page.locator("#id_next").click()
            page.wait_for_load_state("domcontentloaded")

            if "/login/" in page.url:
                raise RuntimeError(
                    "Login may have failed. Check credentials, 2FA or CAPTCHA."
                )

            print("Login completed.")

            print("Opening web apps dashboard...")
            page.goto(WEBAPP_URL, wait_until="domcontentloaded")

            renew_button = page.locator(
                'input[type="submit"][value="Run until 1 month from today"]'
            )

            renew_button.wait_for(state="visible", timeout=15000)

            print("Renewal button found.")
            print("Clicking renewal button...")

            try:
                with page.expect_navigation(
                    wait_until="domcontentloaded",
                    timeout=30000
                ):
                    renew_button.click()
            except PlaywrightTimeoutError:
                print("No full page navigation detected.")

            page.wait_for_timeout(2000)

            if page.locator("#id_auth-username").count() > 0:
                raise RuntimeError("Redirected to login. Session may have expired.")

            print("Renewal request submitted.")
            print("Dashboard URL:", page.url)
            print("Please verify the updated expiry date in the dashboard.")

        except Exception:
            page.screenshot(
                path="pythonanywhere-renew-error.png",
                full_page=True
            )
            raise

        finally:
            browser.close()


if __name__ == "__main__":
    try:
        renew_pythonanywhere()
    except Exception as error:
        print(f"Automation failed: {error}")
        sys.exit(1)
