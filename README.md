<p align="center">
  <img src="assets/banner.svg" alt="MergeXcybe: A Unified Linux Cybersecurity Toolkit" width="100%">
</p>

<p align="center">
  <strong>Automate the setup and management of security tools for Penetration Testing, Digital Forensics and Reverse Engineering.</strong>
</p>

<p align="center">
  <a href="https://www.ijcrt.org/viewpaperforall.php?paper=IJCRT2612863"><img src="https://img.shields.io/badge/Research-IJCRT2612863-00ff9c?style=for-the-badge&labelColor=0d1117" alt="Published research"></a>
  <img src="https://img.shields.io/badge/Catalogue-669%20tools-00ff9c?style=for-the-badge&labelColor=0d1117" alt="669 catalogued tools">
  <img src="https://img.shields.io/badge/Python-3.10%2B-00ff9c?style=for-the-badge&logo=python&logoColor=white&labelColor=0d1117" alt="Python 3.10+">
  <img src="https://img.shields.io/badge/Platform-Linux-00ff9c?style=for-the-badge&logo=linux&logoColor=white&labelColor=0d1117" alt="Linux">
  <img src="https://img.shields.io/badge/Interface-CLI%20%7C%20TUI-00ff9c?style=for-the-badge&labelColor=0d1117" alt="CLI and TUI">
  <img src="https://img.shields.io/badge/Status-Active%20Development-00ff9c?style=for-the-badge&labelColor=0d1117" alt="Active development">
</p>

<p align="center">
  <a href="#-research-publication">Research</a> •
  <a href="#-quick-start">Quick Start</a> •
  <a href="#-commands">Commands</a> •
  <a href="#-terminal-dashboard">Dashboard</a> •
  <a href="#-architecture">Architecture</a> •
  <a href="https://github.com/mohammedsamisami/Payloads">Payload Library</a>
</p>

> [!IMPORTANT]
> 📄 **MergeXcybe is published research.** Read the peer-reviewed paper in IJCRT, December 2026: **[IJCRT2612863](https://www.ijcrt.org/viewpaperforall.php?paper=IJCRT2612863)**

---

## `>` Overview

**MergeXcybe** is an open-source cybersecurity toolkit that turns a supported Linux distribution into an organised security research and testing environment.

Instead of switching between specialised security distributions, you get one platform to install, manage and access security tools through a command-line interface (CLI) and an interactive terminal dashboard (TUI), while keeping the flexibility of a general-purpose Linux system.

| Domain | Focus | Catalogued tools |
|---|---|---:|
| 🔴 **Penetration Testing** | Reconnaissance, vulnerability assessment and security testing | 484 |
| 🔵 **Digital Forensics** | Digital evidence examination and forensic investigation | 107 |
| 🟣 **Reverse Engineering** | Static and dynamic analysis of software and binaries | 78 |

<sub>Counts as reported in the research paper (December 2026). Some entries are source checkouts only.</sub>

## `>` Research Publication

### MergeXcybe: A Manifest-Driven Framework for Building a Cybersecurity Lab on a General-Purpose Linux Distribution

| Detail | Information |
|---|---|
| **Journal** | International Journal of Creative Research Thoughts (IJCRT) |
| **ISSN** | 2320-2882 |
| **Volume / Issue** | 14 / 12, December 2026 |
| **Pages** | i361–i372 |
| **Paper ID** | IJCRT2612863 |
| **Registration ID** | 404671 |
| **Licence** | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) (open access) |

**Authors:** Mohammed Abdul Mueed, Mohammed Sami, Syed Maqsood ul Hassan, Shahid Patel, Shaziya Anjum  
**Affiliation:** Navodaya Institute of Technology

📄 **[Read online](https://www.ijcrt.org/viewpaperforall.php?paper=IJCRT2612863)** • ⬇️ **[Download PDF](https://ijcrt.org/papers/IJCRT2612863.pdf)**

<details>
<summary><b>Cite this work (IEEE and BibTeX)</b></summary>

**IEEE**

```text
M. A. Mueed, M. Sami, S. M. U. Hassan, S. Patel, and S. Anjum, "MergeXcybe: A
manifest-driven framework for building a cybersecurity lab on a general-purpose
Linux distribution," International Journal of Creative Research Thoughts (IJCRT),
vol. 14, no. 12, pp. i361-i372, Dec. 2026.
```

**BibTeX**

```bibtex
@article{mergexcybe2026,
  author  = {Mueed, Mohammed Abdul and Sami, Mohammed and Hassan, Syed Maqsood ul and Patel, Shahid and Anjum, Shaziya},
  title   = {{MergeXcybe}: A Manifest-Driven Framework for Building a Cybersecurity Lab on a General-Purpose Linux Distribution},
  journal = {International Journal of Creative Research Thoughts},
  volume  = {14},
  number  = {12},
  pages   = {i361--i372},
  year    = {2026},
  month   = dec,
  issn    = {2320-2882},
  url     = {https://www.ijcrt.org/viewpaperforall.php?paper=IJCRT2612863}
}
```

</details>

## `>` Features

| Feature | What you get |
|---|---|
| **Unified environment** | Manage tools across three security domains |
| **Automated installation** | Set up tools through a centralised installer |
| **CLI and TUI** | Work from the command line or a Textual dashboard |
| **Domain manifests** | Tools are defined in JSON files per domain |
| **Python isolation** | Separate environments reduce dependency conflicts |
| **Resource limits** | Configurable CPU, memory and time limits |
| **Audit logging** | Records of supported tool execution |
| **Libraries** | GRC frameworks, learning resources and payloads |
| **Hardened installer** | Handles common failures, with automated tests |

## `>` Screenshots

| Dashboard | Tool Registry |
|:---:|:---:|
| <img src="https://ijcrt.org/html/IJCRT2612863-f3.jpg" alt="Dashboard with total, installed, missing and running counts" width="100%"> | <img src="https://ijcrt.org/html/IJCRT2612863-f4.jpg" alt="Tool registry showing installed, cloned and missing tools" width="100%"> |

<sub>Figures 3 and 4 from the published paper.</sub>

## `$` Quick Start

**Requirements:** a supported Linux distribution, Python 3.10+, Git, an internet connection and root privileges for system-level installation.

```bash
git clone https://github.com/mohammedsamisami/MergeXcybe.git
cd MergeXcybe
sudo ./install.sh
```

**Supported:** Ubuntu · Debian · Fedora · Linux Mint  
**Primary installation documentation:** Ubuntu 24.04 LTS

> [!TIP]
> A full installation makes many changes to the system. A virtual machine with a snapshot is recommended.

<details>
<summary><b>What the installer does</b></summary>

1. Detects your distribution and package manager.
2. Installs core build dependencies.
3. Creates the `/opt/mergexcybe/` directory structure.
4. Installs the `mergexcybe` CLI in its own virtual environment.
5. Clones the community payload library.
6. Installs tools registered in `mergexcybe/domains/*.json`.

The script continues only after you accept the legal and ethical use disclaimer. It is designed to be rerunnable, and handles existing installations and cloned repositories without repeating completed work.

</details>

## `$` Commands

| Command | Description |
|---|---|
| `mergexcybe` | Launch the interactive dashboard |
| `mergexcybe list` | List tools and installation status |
| `mergexcybe list --domain pentest` | Filter by domain: `pentest`, `forensics`, `reversing` |
| `mergexcybe install nmap` | Install a specific tool |
| `mergexcybe run nmap -sV scanme.nmap.org` | Run a tool with resource limits |
| `mergexcybe update` | Update installed tools |

## `>` Terminal Dashboard

Run `mergexcybe` with no subcommand to open the Textual dashboard. It uses the same backend and tool manifests as the CLI.

To launch the installed dashboard with administrative privileges:

```bash
sudo "$(command -v mergexcybe)" --no-banner
```

**Inside the dashboard you can:**

- Browse the tool registry by domain and search for tools
- Install one tool or all missing tools, reinstall and update
- View installation output and track status
- Open tools in an external terminal, or run them in the dashboard with live output
- Browse the payload, GRC and resources libraries
- Manage running processes and keep audit logs

### Launch a tool

1. Press <kbd>2</kbd> to open the tool registry, or <kbd>3</kbd>, <kbd>4</kbd>, <kbd>5</kbd> for a domain.
2. Use the search box or arrow keys to find a tool.
3. Press <kbd>Enter</kbd> to open it in a terminal window.

If no graphical terminal is available, the dashboard falls back to the current terminal.

### Run with resource limits

Select a tool, press <kbd>d</kbd> and choose **RUN HERE**. You can set limits, watch stdout and stderr, and stop the process.

| Resource | Default limit |
|---|---:|
| CPU time | 300 seconds |
| Memory | 1024 MB |
| Timeout | 600 seconds |

Arguments are passed directly to the executable, not through a shell.

> [!NOTE]
> Tools opened in a separate terminal window run as normal commands, without these limits.

### Stop a process

- <kbd>Ctrl</kbd>+<kbd>C</kbd> stops tools in external terminals.
- **STOP PROCESS** or <kbd>s</kbd> stops dashboard-managed jobs.
- <kbd>Esc</kbd> returns to the previous screen. Running jobs can be reopened from **Activity**.

<details>
<summary><b>⌨️ All keyboard shortcuts</b></summary>

| Key | Action | Key | Action |
|:---:|---|:---:|---|
| <kbd>1</kbd> | Dashboard | <kbd>r</kbd> | Refresh status |
| <kbd>2</kbd> | Tool Registry | <kbd>i</kbd> | Install missing tools |
| <kbd>3</kbd> | Penetration Testing | <kbd>u</kbd> | Update installed tools |
| <kbd>4</kbd> | Digital Forensics | <kbd>p</kbd> | Payload library |
| <kbd>5</kbd> | Reverse Engineering | <kbd>g</kbd> | GRC library |
| <kbd>/</kbd> | Search | <kbd>e</kbd> | Resources library |
| <kbd>Enter</kbd> | Select or open | <kbd>s</kbd> | Stop running process |
| <kbd>d</kbd> | Tool details | <kbd>c</kbd> | Clear console |
| <kbd>Esc</kbd> | Go back | <kbd>q</kbd> | Quit |

</details>

## `>` GRC and Resources Libraries

Two read-only reference libraries are built into the dashboard. Browse by category, entry and details, with links to official documentation.

<details>
<summary><b>Governance, Risk and Compliance</b></summary>

- NIST AI Risk Management Framework
- MITRE ATLAS
- EU AI Act
- NIST Cybersecurity Framework
- NIST SP 800 series
- ISO 27001, ISO 27002 and ISO 31000
- CIS Controls
- NIST Privacy Framework
- India Digital Personal Data Protection Act

</details>

<details>
<summary><b>Cybersecurity resources</b></summary>

- Free cybersecurity books
- OWASP documentation
- HackTricks
- PayloadsAllTheThings
- Security research repositories
- Curated cybersecurity resource collections

</details>

## `>` Architecture

```mermaid
flowchart LR
    U([User]) --> CLI["CLI (Click)"]
    U --> TUI["Dashboard (Textual)"]
    CLI --> CORE{{Core modules}}
    TUI --> CORE
    M[("Domain manifests")] --> CORE
    CORE --> I[Installer]
    CORE --> R[Runner]
    I --> S[System packages]
    I --> P[Isolated Python venvs]
    R --> L[("SQLite audit log")]

    classDef box fill:#0d1117,stroke:#00ff9c,color:#e6edf3;
    class U,CLI,TUI,CORE,M,I,R,S,P,L box;
```

### Python tool isolation

Each pip-installed tool gets its own virtual environment, so its dependencies cannot interfere with the dashboard or other Python tools.

```text
/opt/mergexcybe/
├── venv/            # main application
├── pytools/         # one environment per Python tool
│   ├── tool-name/
│   └── another-tool/
├── tools/
├── payloads/
├── scripts/
└── logs/
```

Distribution packages, Go programs and custom commands still change the host system.

<details>
<summary><b>Ubuntu 24.04 and PEP 668</b></summary>

The installer avoids Ubuntu's externally managed system Python.

- The main application uses `/opt/mergexcybe/venv/`.
- Python security tools use environments under `/opt/mergexcybe/pytools/`.
- The installer does not use `--break-system-packages`.

</details>

<details>
<summary><b>Installation hardening</b></summary>

- Existing Git checkouts
- Repository clone and update operations
- Isolated Python environments
- Third-party APT repository configuration
- Signing-key validation
- Missing toolchains
- Installation failure reporting

</details>

<details>
<summary><b>Project structure</b></summary>

```text
MergeXcybe/
├── install.sh
├── README.md
├── CHANGELOG.md
├── pyproject.toml
├── requirements.txt
├── mergexcybe/
│   ├── cli.py
│   ├── core/
│   │   ├── distro.py
│   │   ├── helpers.py
│   │   ├── installer.py
│   │   ├── library.py
│   │   ├── logger.py
│   │   ├── manifest.py
│   │   ├── payloads.py
│   │   └── runner.py
│   ├── domains/
│   │   ├── forensics.json
│   │   ├── pentest.json
│   │   └── reversing.json
│   ├── library/
│   │   ├── grc.json
│   │   └── resources.json
│   ├── tui/
│   ├── ui/
│   └── workflows/
├── assets/
├── scripts/
└── tests/
```

</details>

## `$` Development

```bash
git clone https://github.com/mohammedsamisami/MergeXcybe.git
cd MergeXcybe

python3 -m venv .venv
source .venv/bin/activate
pip install -e .

export MERGEXCYBE_HOME="$PWD/.mergexcybe-dev"

mergexcybe --help                # CLI
python -m mergexcybe.tui.app     # dashboard
```

**Testing**

```bash
pip install pytest
pytest tests
```

The tests cover backend functionality, installation helpers, tool management, dashboard interactions, banner generation and reference libraries. Linux is required for the full test suite.

## `>` Roadmap

- [ ] `mergexcybe payload`: payload library search and management
- [ ] `mergexcybe encode`: encoding and transformation utilities
- [ ] Docker Compose-based vulnerable lab environments
- [ ] `mergexcybe report generate`: HTML and PDF reports
- [ ] Expanded tool coverage
- [ ] Additional automation and integrations

**Long-term:** multi-user sandboxing, encrypted cloud synchronisation, a plugin system and ARM64 support.

## `>` Contributing

Contributions, suggestions, bug reports and feature requests are welcome.

1. Fork the repository.
2. Create a feature branch.
3. Make your changes.
4. Test your changes.
5. Submit a pull request.

Please ensure contributions follow responsible security research practices.

## `!` Security and Disclaimer

If you discover a vulnerability in MergeXcybe, report it through the repository's security reporting process rather than publicly disclosing an exploitable issue.

> [!WARNING]
> MergeXcybe is developed for educational purposes, authorised security testing, digital forensics and legitimate security research. You are responsible for complying with applicable laws and for having proper authorisation before testing any system or network.

## `>` Author

**Mohammed Sami**  
Cybersecurity Researcher | Offensive Security & AI Agent Security

- GitHub: [mohammedsamisami](https://github.com/mohammedsamisami)
- Project: [MergeXcybe](https://github.com/mohammedsamisami/MergeXcybe)

## `>` Acknowledgements

MergeXcybe builds on the work of the open-source cybersecurity community and the developers who maintain the integrated tools and resources.

---

<p align="center">
  <strong>MergeXcybe</strong><br>
  <sub><code>Unified Tools. Multiple Domains. One Linux Environment.</code></sub>
</p>
