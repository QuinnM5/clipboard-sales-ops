# Write-up

## Matching approach

I crawl the Bellhaven site and match each location to CRM accounts on address first: street and zip, or street, city and state when a zip is wrong. Next comes exact name in the same city, which catches Ashtabula's PO box. A similar name alone never links, so Union Square Senior Living and the Colorado Amberly Manor became review cards, and both were rejected. Each match is checked for a wrong parent, outdated name, stale address or duplicates, and every fix is a review card with its evidence and exact API calls. Nothing is written until a reviewer approves it, and decided cards don't come back on a re-run. The billing SOP gave Marietta and Tiffin new Bellhaven accounts while their old ones stay untouched; Lima and Findlay had no AR and moved directly. Sandusky's buyer, Millstone, already had an account at its address, so I linked to it instead of creating a second one. Accounts missing from the site with no successor went to Needs Review.

## How I used AI tools

Claude Code built the pipeline and review app, and I made each decision against the brief. Reviewer agents that hadn't seen my reasoning checked the plan and code; one caught a rule that would have inactivated a billing account. 71 tests run against a fake CRM, and I rehearsed the review on a simulated copy first. After the three decisions in the video, Claude applied the remaining 28 from a checklist I had approved.

## What I'd build next

I'd move contacts off duplicate accounts, sync administrators from the website, and put the decision log in shared storage so the daily run can move to GitHub Actions.
