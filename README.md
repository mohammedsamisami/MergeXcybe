# MergeXcybe

<p align="center">
  <strong>A Unified Linux Cybersecurity Toolkit</strong>
</p>

<p align="center">
  Automate the setup and management of security tools across Penetration Testing, Digital Forensics, and Reverse Engineering.
</p>

<p align="center">
  <a href="https://github.com/mohammedsamisami/MergeXcybe">GitHub Repository</a> •
  <a href="https://github.com/mohammedsamisami/Payloads">Payload Library</a>
</p>

![Python](https://img.shields.io/badge/Python-3-blue?logo=python)
![Platform](https://img.shields.io/badge/Platform-Linux-green?logo=linux)
![Interface](https://img.shields.io/badge/Interface-CLI%20%7C%20TUI-purple)
![Status](https://img.shields.io/badge/Status-Active%20Development-orange)

---

## Overview

**MergeXcybe** is an open-source cybersecurity toolkit designed to transform supported Linux distributions into an organised security research and testing environment.

Instead of switching between multiple specialised security distributions, MergeXcybe provides a unified platform for installing, managing, and accessing security tools through a command-line interface (CLI) and an interactive terminal dashboard (TUI).

The project focuses on three core domains:

- **Penetration Testing** – Reconnaissance, vulnerability assessment, and security testing.
- **Digital Forensics** – Digital evidence examination and forensic investigation.
- **Reverse Engineering** – Static and dynamic analysis of software and binaries.

MergeXcybe aims to simplify cybersecurity lab deployment while maintaining the flexibility of a general-purpose Linux environment.

## Project Status

MergeXcybe currently includes:

- Automated Linux installation and environment setup.
- Unified command-line interface.
- Interactive Textual-based terminal dashboard.
- Domain-based security tool manifests.
- Tool installation, update, and execution management.
- Isolated Python environments for Python-based tools.
- GRC frameworks and cybersecurity resource libraries.
- External payload library integration.
- Installation hardening and automated test coverage.

The project is under active development. Additional modules and capabilities are planned for future releases.

## Supported Domains

| Domain | Description |
|---|---|
| Penetration Testing | Security assessment and vulnerability testing |
| Digital Forensics | Digital investigation and evidence analysis |
| Reverse Engineering | Static and dynamic software analysis |

## Supported Linux Distributions

- Ubuntu
- Debian
- Fedora
- Linux Mint

**Primary installation documentation:** Ubuntu 24.04 LTS.

## Features

- **Unified Security Environment:** Manage tools across three cybersecurity domains.
- **Automated Installation:** Install security tools through a centralised installer.
- **Interactive Dashboard:** Navigate tools through a Textual terminal interface.
- **Command-Line Interface:** Perform tool management directly from the terminal.
- **Isolated Python Environments:** Reduce dependency conflicts between Python-based tools.
- **Resource-Limited Execution:** Run supported commands with configurable CPU, memory, and time limits.
- **GRC Library:** Browse cybersecurity governance, risk, and compliance frameworks.
- **Resource Library:** Access curated security documentation and learning resources.
- **Audit Logging:** Maintain records of supported tool execution activities.

## Installation

### Requirements

- A supported Linux distribution.
- Python 3.
- Git.
- Internet connectivity.
- Root privileges for system-level tool installation.

### Quick Start

```bash
git clone https://github.com/mohammedsamisami/MergeXcybe.git
cd MergeXcybe
sudo ./install.sh
```

### Installer Operations

The installer will:

1. Detect your distribution and package manager.
2. Install core build dependencies.
3. Create the `/opt/mergexcybe/` directory structure.
4. Install the `mergexcybe` CLI in its isolated virtual environment.
5. Clone the community payload library.
6. Install tools registered in `mergexcybe/domains/*.json`.

The installer is designed to be rerunnable. Existing installations and cloned repositories are handled without unnecessarily repeating completed work.

## Command-Line Interface (CLI)

```bash
mergexcybe list
mergexcybe list --domain pentest
mergexcybe install nmap
mergexcybe run nmap -sV target.com
mergexcybe update
mergexcybe
```

| Command | Description |
|---|---|
| `mergexcybe list` | List available tools and installation status |
| `mergexcybe list --domain pentest` | Filter tools by domain |
| `mergexcybe install nmap` | Install a specific tool |
| `mergexcybe run nmap -sV target.com` | Execute a tool with resource limits |
| `mergexcybe update` | Update installed tools |
| `mergexcybe` | Launch the interactive dashboard |

Supported domain filters: `pentest`, `forensics`, and `reversing`.

## Interactive Terminal Dashboard (TUI)

Running `mergexcybe` without a subcommand launches the Textual-based terminal dashboard.

The dashboard provides:

- Centralised security tool registry.
- Domain-based navigation.
- Tool installation and reinstallation.
- Tool updates and status refresh.
- External terminal launching.
- In-dashboard execution with live output.
- Configurable CPU, memory, and timeout limits.
- Payload library browser.
- GRC frameworks library.
- Cybersecurity resources library.
- Process management and audit logging.

The dashboard uses the same backend and tool manifests as the CLI.

### Running the TUI in Development

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
export MERGEXCYBE_HOME="$PWD/.mergexcybe-dev"
python -m mergexcybe.tui.app
```

To launch the installed dashboard with administrative privileges:

```bash
sudo "$(command -v mergexcybe)" --no-banner
```

### Launching Security Tools

1. Press `2` to open the tool registry.
2. Press `3`, `4`, or `5` to open a specific domain.
3. Use the search box or arrow keys to find a tool.
4. Select a tool and press `Enter` to open it in a terminal window.

The dashboard can launch tools in separate terminal windows or fall back to the current terminal when a graphical terminal is unavailable.

### Executing Tools with Resource Limits

Select a tool, press `d`, and choose **RUN HERE**.

The execution dialog supports:

- Configurable CPU limits.
- Configurable memory limits.
- Execution timeouts.
- Live stdout and stderr output.
- Process termination.
- Execution audit logging.

Default limits:

| Resource | Default |
|---|---:|
| CPU limit | 300 seconds |
| Memory limit | 1024 MB |
| Timeout | 600 seconds |

Arguments are passed directly to the executable rather than through a shell.

### Managing Tool Installation

The dashboard supports:

- Installing individual tools.
- Installing all missing tools.
- Reinstalling existing tools.
- Updating installed tools.
- Viewing installation output.
- Tracking installation status.

System-level package installation requires root privileges.

### Process Management

Tools running in the dashboard can be stopped through the execution console.

- `Ctrl+C` stops tools running in external terminals.
- `STOP PROCESS` or `s` stops dashboard-managed jobs.
- `Esc` returns to the previous screen.
- Running jobs can be reopened through the Activity section.

### Keyboard Shortcuts

| Key | Action |
|---|---|
| `1` | Dashboard |
| `2` | Tool Registry |
| `3` | Penetration Testing |
| `4` | Digital Forensics |
| `5` | Reverse Engineering |
| `/` | Search |
| `Enter` | Select or open |
| `d` | Tool details |
| `r` | Refresh status |
| `i` | Install missing tools |
| `u` | Update installed tools |
| `p` | Payload library |
| `g` | GRC library |
| `e` | Resources library |
| `q` | Quit |
| `s` | Stop running process |
| `c` | Clear console |
| `Esc` | Go back |

## GRC and Resources Libraries

MergeXcybe includes two read-only reference libraries accessible through the dashboard.

### Governance, Risk and Compliance (GRC)

The GRC library includes references to:

- NIST AI Risk Management Framework.
- MITRE ATLAS.
- EU AI Act.
- NIST Cybersecurity Framework.
- NIST SP 800 series.
- ISO 27001, ISO 27002 and ISO 31000.
- CIS Controls.
- NIST Privacy Framework.
- India Digital Personal Data Protection Act.

### Cybersecurity Resources

The resources library provides access to:

- Free cybersecurity books.
- OWASP documentation.
- HackTricks.
- PayloadsAllTheThings.
- Security research repositories.
- Curated cybersecurity resource collections.

The libraries support browsing by category, entry and details, with links to official documentation and available resources.

## Installation Architecture

MergeXcybe uses separate environments to reduce dependency conflicts.

### Python Tool Isolation

Python-based security tools are installed into individual virtual environments:

```text
/opt/mergexcybe/
├── venv/
├── pytools/
│   ├── tool-name/
│   └── another-tool/
├── tools/
├── payloads/
├── scripts/
└── logs/
```

Each Python tool receives its own environment. This prevents its dependencies from interfering with the dashboard or other Python tools.

### Ubuntu 24.04 and PEP 668

The installer avoids installing packages into Ubuntu's externally managed system Python.

- The main application uses `/opt/mergexcybe/venv/`.
- Python security tools use isolated environments under `/opt/mergexcybe/pytools/`.
- The installer does not use `--break-system-packages`.

### Installation Hardening

The installer includes handling for:

- Existing Git checkouts.
- Repository clone and update operations.
- Isolated Python environments.
- Third-party APT repository configuration.
- Signing-key validation.
- Missing toolchains.
- Installation failure reporting.

## Project Structure

```text
MergeXcybe/
│
├── install.sh
├── README.md
├── CHANGELOG.md
├── pyproject.toml
├── requirements.txt
│
├── mergexcybe/
│   ├── cli.py
│   │
│   ├── core/
│   │   ├── distro.py
│   │   ├── helpers.py
│   │   ├── installer.py
│   │   ├── library.py
│   │   ├── logger.py
│   │   ├── manifest.py
│   │   ├── payloads.py
│   │   └── runner.py
│   │
│   ├── domains/
│   │   ├── forensics.json
│   │   ├── pentest.json
│   │   └── reversing.json
│   │
│   ├── library/
│   │   ├── grc.json
│   │   └── resources.json
│   │
│   ├── tui/
│   ├── ui/
│   └── workflows/
│
├── assets/
├── scripts/
└── tests/
```

## Testing

Run the test suite from the project directory:

```bash
pip install pytest
pytest tests
```

The tests cover backend functionality, installation helpers, tool management, dashboard interactions, banner generation and reference libraries.

Linux is required for the full test suite.

## Local Development

```bash
git clone https://github.com/mohammedsamisami/MergeXcybe.git
cd MergeXcybe

python3 -m venv .venv
source .venv/bin/activate

pip install -e .

export MERGEXCYBE_HOME="$PWD/.mergexcybe-dev"

mergexcybe --help
```

## Roadmap

Planned development includes:

- `mergexcybe payload` – Payload library search and management.
- `mergexcybe encode` – Encoding and transformation utilities.
- Docker Compose-based vulnerable lab environments.
- `mergexcybe report generate` – Report generation in HTML and PDF formats.
- Expanded tool coverage.
- Additional automation and integration capabilities.

Long-term ideas include multi-user sandboxing, encrypted cloud synchronisation, a plugin system and ARM64 support.

## Contributing

Contributions, suggestions, bug reports and feature requests are welcome.

1. Fork the repository.
2. Create a feature branch.
3. Make your changes.
4. Test your changes.
5. Submit a pull request.

Please ensure that contributions follow responsible security research practices.

## Security

If you discover a security vulnerability in MergeXcybe, please report it responsibly through the repository's security reporting process rather than publicly disclosing an exploitable issue.

## Disclaimer

MergeXcybe is developed for educational purposes, authorised security testing, digital forensics and legitimate security research.

Users are responsible for ensuring that their activities comply with applicable laws and that they have proper authorisation before testing systems or networks.

## Author

**Mohammed Sami**

Cybersecurity Researcher | Offensive Security & AI Agent Security

- GitHub: [mohammedsamisami](https://github.com/mohammedsamisami)
- Project: [MergeXcybe](https://github.com/mohammedsamisami/MergeXcybe)

## Acknowledgements

MergeXcybe builds upon the work of the open-source cybersecurity community and the developers who maintain the tools and resources integrated into the project.

---

<p align="center">
  <strong>MergeXcybe</strong>
  <br>
  Unified Tools. Multiple Domains. One Linux Environment.
</p>
