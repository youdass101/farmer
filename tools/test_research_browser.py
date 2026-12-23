"""Exercise R&D through the synthetic localhost preview, not the farm database.

Start tools/preview_analytics.py 8767 first. Requires local Chrome, Playwright and
Pillow. Produces screenshots under .test-artifacts and synthetic experiment data.
"""
from io import BytesIO
from pathlib import Path
from uuid import uuid4
from PIL import Image
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
BASE = "http://127.0.0.1:8767"


def save_form(page):
    """Submit the visible R&D form and wait for its redirect before reading the URL."""
    page.locator(".research-form").get_by_role("button", name="Save", exact=True).click()
    page.wait_for_load_state()
    assert not page.locator(".research-form .errorlist").count(), page.locator(".research-form").inner_text()


def create_tray(page, experiment_id, label, control=False):
    """Create a tray with explicit initial inputs via the real parent-prefilled form."""
    page.goto(f"{BASE}/research/trays/new?experiment={experiment_id}")
    form = page.locator(".research-form")
    form.locator("[name='label']").fill(label)
    form.locator("[name='seeded_on']").fill("2026-12-01")
    form.locator("[name='tray_count']").fill("1")
    form.locator("[name='seed_grams']").fill("23")
    form.locator("[name='medium']").select_option(index=1)
    form.locator("[name='medium_ml']").fill("3000")
    form.locator("[name='covering_method']").fill("Paper" if control else "Lid")
    form.locator("[name='is_control']").set_checked(control)
    save_form(page)
    return int(page.url.rsplit("/", 1)[1])


def add_observation(page, tray_id, day, temperature, photo=False):
    """Record conditions and an optional generated photo; return to the real timeline."""
    page.goto(f"{BASE}/research/trays/{tray_id}/journal/new")
    form = page.locator(".research-form")
    form.locator("[name='observed_at']").fill(f"2026-12-{day:02d}T09:30")
    form.locator("[name='notes']").fill(f"Synthetic inspection on day {day - 1}")
    form.get_by_text("Structured measurements (optional)", exact=True).click()
    form.locator("[name='temperature_c']").fill(str(temperature))
    form.locator("[name='humidity_percent']").fill("60")
    form.locator("[name='visible_mold']").select_option("false")
    if photo:
        buffer = BytesIO()
        Image.new("RGB", (800, 600), (80, 140, 60)).save(buffer, format="PNG")
        form.get_by_text("Photos (optional)", exact=True).click()
        form.locator("[name='images']").set_input_files({"name": "seedlings.png", "mimeType": "image/png", "buffer": buffer.getvalue()})
        form.locator("[name='image_description']").fill("Synthetic seedlings")
    save_form(page)
    assert "Chronological timeline" in page.content()


def complete_testing_tray(page, tray_id, status):
    """Record a measured harvest or a dated waste reason through the outcome form."""
    page.goto(f"{BASE}/research/trays/{tray_id}/complete")
    form = page.locator(".research-form")
    form.locator("[name='status']").select_option(status)
    form.locator("[name='completed_on']").fill("2026-12-10")
    if status == "harvested":
        form.locator("[name='harvest_grams']").fill("140")
    else:
        form.locator("[name='waste_reason']").select_option("mold")
    form.locator("[name='final_observations']").fill("Synthetic final inspection")
    save_form(page)


def main():
    """Run creation/journal/image/completion workflows and 3-size rendering checks.

    Takes no arguments. Writes only synthetic preview records/PNG artifacts and
    returns normally on success; failed assertions identify the broken workflow.
    """
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path="C:/Program Files/Google/Chrome/Application/chrome.exe", headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 1000})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.route("https://**/*", lambda route: route.abort())
        page.goto(BASE + "/research/experiments/new")
        form = page.locator(".research-form")
        form.locator("[name='name']").fill("Covering browser trial " + uuid4().hex[:6])
        form.locator("[name='crop']").select_option(index=1)
        form.locator("[name='objective']").fill("Investigate covering")
        form.locator("[name='start_date']").fill("2026-12-01")
        save_form(page)
        experiment_id = int(page.url.rsplit("/", 1)[1])
        first = create_tray(page, experiment_id, "Control", control=True)
        add_observation(page, first, 2, 20, photo=True)
        assert page.locator(".research-photos img").first.evaluate("image => image.complete && image.naturalWidth > 0")
        add_observation(page, first, 4, 24)
        second = create_tray(page, experiment_id, "Lid method")
        add_observation(page, second, 2, 21)
        complete_testing_tray(page, first, "harvested")
        complete_testing_tray(page, second, "wasted")
        page.goto(f"{BASE}/research/experiments/{experiment_id}/complete")
        form = page.locator(".research-form")
        form.locator("[name='completed_on']").fill("2026-12-10")
        form.locator("[name='outcome']").select_option("inconclusive")
        form.locator("[name='conclusion']").fill("More measurements required; no automated recommendation.")
        save_form(page)
        assert "Inconclusive" in page.content()
        # Later result review must preserve the completed record and its original dates.
        page.get_by_role("link", name="Review / update conclusions").click()
        form = page.locator(".research-form")
        form.locator("[name='outcome']").select_option("unsuccessful")
        form.locator("[name='conclusion']").fill("Synthetic reviewed conclusion; repeat the trial.")
        save_form(page)
        assert "Unsuccessful" in page.content()
        routes = {"dashboard": "/research", "journal": f"/research/trays/{first}",
                  "comparison": f"/research/experiments/{experiment_id}/compare",
                  "quick-note": f"/research/trays/{first}/journal/new"}
        for width in [1440, 390, 320]:
            page.set_viewport_size({"width": width, "height": 1000})
            for name, route in routes.items():
                response = page.goto(BASE + route)
                assert response.status == 200
                size = page.evaluate("({page:document.documentElement.scrollWidth, viewport:innerWidth})")
                assert size["page"] <= size["viewport"], (name, width, size)
                assert page.locator(".research [style]").count() == 0
                if name == "comparison":
                    page.wait_for_selector(".insights-chart svg")
                page.screenshot(path=str(ROOT / ".test-artifacts" / f"research-{name}-{width}.png"), full_page=True)
                print(f"PASS R&D {name} at {width}px", flush=True)
        assert not errors, errors
        print("PASS experiment/tray creation, journal photos, results, comparison charts and JavaScript errors", flush=True)
        browser.close()


if __name__ == "__main__":
    main()
