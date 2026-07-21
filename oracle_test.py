import asyncio
from playwright.async_api import async_playwright

async def test():
    async with async_playwright() as p:
        browser = await p.chromium.launch()
        page = await browser.new_page()
        await page.goto('https://egug.fa.us2.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1/job/26010680', wait_until='networkidle')
        
        await asyncio.sleep(5)
        
        selectors = [
            'button:has-text("Apply")',
            'a:has-text("Apply")',
            '[data-automation-id="applyButton"]',
            '.apply-button',
            'button[class*="apply"]'
        ]
        
        for sel in selectors:
            elements = await page.query_selector_all(sel)
            for el in elements:
                text = await el.inner_text()
                print(f"Selector '{sel}': '{text.strip()}'")
                
        await browser.close()

asyncio.run(test())
