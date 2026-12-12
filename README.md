# Resources Scraper

Automated pipeline for discovering, collecting, and organizing free programming learning resources.

The project searches for educational materials, tutorials, documentation, courses, and open-source learning repositories related to programming.

The collection process runs through Python and GitHub Actions, generating an organized Markdown catalog.

## Features

- Collects curated programming learning resources.
- Searches GitHub for educational repositories.
- Filters GitHub repositories by approved open-source licenses.
- Organizes resources by programming category.
- Removes duplicate URLs.
- Generates Markdown reports.
- Runs automated tests.
- Supports scheduled execution through GitHub Actions.

## Project Structure

```text
resources-scraper/
│
├── main.py
├── requirements.txt
├── config.json
├── test_resources.py
├── .gitignore
│
├── data/
│   └── resources.md
│
└── .github/
    └── workflows/
        └── resources.yml
```

## Categories

The initial collection focuses on:

- Python
- JavaScript
- HTML and CSS
- SQL and Databases
- Algorithms and Data Structures
- Web Development

## Resource Types

The scraper focuses on freely accessible educational materials:

- Programming tutorials
- Technical documentation
- Free courses
- Open educational books
- Programming exercises
- Learning guides
- Open-source educational repositories

Free access does not necessarily mean open-source licensing. Each resource should be checked for its own usage and distribution terms.

## Requirements

- Python 3.10+
- pip
- Git

## Installation

Clone the repository:

```bash
git clone https://github.com/USERNAME/resources-scraper.git
cd resources-scraper
```

Create a virtual environment:

```bash
python -m venv .venv
```

Activate it on Windows:

```powershell
.\.venv\Scripts\Activate.ps1
```

Install dependencies:

```bash
pip install -r requirements.txt
```

## Usage

Run the scraper:

```bash
python main.py
```

The generated catalog will be saved to:

```text
data/resources.md
```

## Tests

Run the automated tests:

```bash
python -m unittest -v
```

The tests cover:

- License filtering
- URL deduplication
- Markdown report generation

## GitHub Actions

The project includes an automated workflow:

```text
.github/workflows/resources.yml
```

The pipeline:

1. Checks out the repository.
2. Sets up Python.
3. Installs dependencies.
4. Runs automated tests.
5. Collects programming resources.
6. Generates the Markdown catalog.
7. Commits updated results.

### Schedule

The workflow is configured to run every 12 hours.

Manual execution is also available through the GitHub Actions interface using `workflow_dispatch`.

GitHub Actions uses UTC for scheduled executions.

## Configuration

Collection settings and resource sources are managed through:

```text
config.json
```

This file defines:

- Curated educational resources
- GitHub search queries
- Programming categories
- Approved SPDX licenses
- Request timeout
- Maximum results per search

The GitHub API is currently accessed without authentication. Unauthenticated requests may encounter rate limits or HTTP 403 responses. These errors are logged without interrupting the collection of other resources.

## Output

The project generates a Markdown catalog containing:

- Resource title and URL
- Description
- Programming category
- Resource type
- Access information
- License information
- Original source

## Technologies

- Python
- Requests
- GitHub REST API
- GitHub Actions
- JSON
- Markdown
- unittest

## License

Check the licenses and terms of use of individual resources at their original sources. The project's own license should be defined separately.

---

**resources-scraper** — Automated discovery and curation of free programming learning resources.