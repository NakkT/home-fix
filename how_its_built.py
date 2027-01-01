"""How Home Fix is built, explained in plain words.

    python how_its_built.py

Each step names the files it talks about. The script stops if one has gone
missing, so the explanation can't quietly fall out of date.
"""

import sys
import textwrap
from pathlib import Path

HERE = Path(__file__).resolve().parent

IDEA = """
A website of step-by-step fixes for things that break at home, an optional
program that watches the home network, and an AI agent that adds a new guide
each day.
"""

# (what this step is, the files that do it, how it works)
STEPS = [
    ('The guides',
     ['fix/data.py'],
     'Every hand-written guide is plain data: urgency, safety warnings, quick checks, steps and tips. Adding a guide means adding one entry.'),
    ('The website',
     ['fix/index.html', 'fix/app.py', 'fix/style.css'],
     'One page with no build step. The part after # in the address picks the screen. Search scores each guide by matching words, with titles counting most.'),
    ('Running Python in the browser',
     ['fix/boot.js', 'fix/vendor/micropython/micropython.wasm'],
     'Browsers only run JavaScript by themselves. boot.js loads MicroPython, a small Python built to run in web pages, hands it the .py files and imports them.'),
    ('Working offline',
     ['fix/sw.js', 'fix/manifest.webmanifest'],
     "A service worker saves the site in the browser, so it still opens when the internet is down. The agent's notes are fetched fresh first."),
    ('The home monitor',
     ['monitor/home_monitor.py'],
     "Uses only Python's standard library. It tests the router, DNS, the web and each device, then walks down that chain so the first broken link explains the rest. It serves the site and the live status to your own network."),
    ('Nest thermostats',
     ['monitor/nest.py', 'monitor/test_nest.py'],
     "The monitor signs in to Google on your computer and passes temperatures back and forth, so the sign-in never reaches the browser or the public website. Phones need a one-time code first, and other websites are refused. test_nest.py checks all of that with pretend thermostats."),
    ('The research agent',
     ['agent/AGENT.md', 'fix/learned.json'],
     'Once a day an AI session follows the instructions in AGENT.md: it grades the homework of Fixer (a small model training on a home PC, uploaded to the fixer-handoff branch), researches one problem, and writes what it learned into learned.json.'),
    ('The guard rails',
     ['agent/check_learned.py', '.github/workflows/agent-check.yml'],
     "Every change to learned.json is checked for format and unsafe advice, and the agent's pull requests may change that one file only."),
]


def main():
    print("How Home Fix is built")
    print()
    print(textwrap.fill(" ".join(IDEA.split()), 78))
    for number, (title, files, explanation) in enumerate(STEPS, 1):
        missing = [f for f in files if not (HERE / f).exists()]
        if missing:
            sys.exit(f"This explanation is out of date. Missing: {', '.join(missing)}")
        print(f"\n{number}. {title}")
        print(f"   Files: {', '.join(files)}")
        print(textwrap.fill(explanation, 78, initial_indent="   ", subsequent_indent="   "))


if __name__ == "__main__":
    main()
