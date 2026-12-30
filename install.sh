#!/usr/bin/env bash
#
# MergeXcybe Toolkit - Installer
# Detects the host Linux distribution, installs core build dependencies,
# creates the MergeXcybe directory structure, and installs the security
# tools listed in mergexcybe/domains/*.json using skip-if-exists logic.
#
# Usage:
#   sudo ./install.sh
#
set -euo pipefail

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
MERGEXCYBE_HOME="${MERGEXCYBE_HOME:-/opt/mergexcybe}"
VENV_DIR="${MERGEXCYBE_HOME}/venv"
TOOL_BIN_DIR="${VENV_DIR}/bin"
REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PAYLOAD_REPO="https://github.com/mohammedsamisami/Payloads.git"

log()  { printf '\033[1;34m[mergexcybe]\033[0m %s\n' "$1"; }
warn() { printf '\033[1;33m[mergexcybe][warn]\033[0m %s\n' "$1"; }
err()  { printf '\033[1;31m[mergexcybe][error]\033[0m %s\n' "$1" >&2; }

require_root() {
    if [[ $EUID -ne 0 ]]; then
        err "This installer must be run with sudo/root privileges."
        exit 1
    fi
}

# ---------------------------------------------------------------------------
# 1. Distribution + package manager detection
# ---------------------------------------------------------------------------
detect_distro() {
    if [[ ! -f /etc/os-release ]]; then
        err "/etc/os-release not found - unsupported system."
        exit 1
    fi
    # shellcheck disable=SC1091
    source /etc/os-release
    DISTRO_ID="${ID:-unknown}"
    DISTRO_LIKE="${ID_LIKE:-}"

    if command -v apt-get &>/dev/null; then
        PKG_MANAGER="apt"
    elif command -v dnf &>/dev/null; then
        PKG_MANAGER="dnf"
    elif command -v pacman &>/dev/null; then
        PKG_MANAGER="pacman"
    else
        err "No supported package manager found (apt/dnf/pacman)."
        err "Detected distro: ${DISTRO_ID} (${DISTRO_LIKE})"
        exit 1
    fi
    log "Detected distro: ${DISTRO_ID} | package manager: ${PKG_MANAGER}"
}

pkg_install() {
    local pkg="$1"
    case "$PKG_MANAGER" in
        apt)    apt-get install -y "$pkg" ;;
        dnf)    dnf install -y "$pkg" ;;
        pacman) pacman -S --noconfirm "$pkg" ;;
    esac
}

pkg_update_index() {
    # One unreachable or unsigned third-party repository makes `apt-get update` exit non-zero.
    # Under `set -e` that used to abort the whole install, so report it and carry on with the
    # package lists apt already has.
    case "$PKG_MANAGER" in
        apt)    apt-get update -y || warn "apt-get update reported errors (a broken third-party repository?); continuing with the existing package lists" ;;
        dnf)    dnf makecache     || warn "dnf makecache reported errors; continuing" ;;
        pacman) pacman -Sy        || warn "pacman -Sy reported errors; continuing" ;;
    esac
}

# Earlier versions wrote third-party apt sources (Kismet, osquery) with an empty keyring when the
# key download failed, which made every later `apt-get update` print NO_PUBKEY errors. Remove
# any such source so the tool is set up cleanly again by the manifest installer.
repair_apt_sources() {
    [[ "$PKG_MANAGER" == "apt" ]] || return 0
    log "Checking third-party apt sources left by earlier runs"
    python3 "${REPO_DIR}/mergexcybe/core/helpers.py" repair-apt || warn "Could not check the apt sources; continuing"
}

# ---------------------------------------------------------------------------
# 2. Core build dependencies (skip-if-exists)
# ---------------------------------------------------------------------------
CORE_DEPS=(python3 python3-pip python3-venv git make gcc curl wget unzip sqlite3 golang-go cargo rustc ruby-full)

# Is this *package* installed? (The old check asked `command -v ${dep%%-*}`, so python3-dev,
# python3-venv and python3-pip were all "already present" merely because `python3` exists, and were
# never installed. Python tools that build a C extension then failed with "Python.h: No such file".)
dep_present() {
    local dep="$1"
    case "$PKG_MANAGER" in
        apt)    dpkg -s "$dep" &>/dev/null ;;
        dnf)    rpm -q "$dep" &>/dev/null ;;
        pacman) pacman -Qi "$dep" &>/dev/null ;;
        *)      command -v "${dep%%-*}" &>/dev/null ;;
    esac
}

install_core_deps() {
    log "Installing core build dependencies..."
    local deps=("${CORE_DEPS[@]}")
    # Compiler, headers and pkg-config so Python tools with C extensions (greenlet, cryptography,
    # lxml ...) can be built when no wheel exists for this Python.
    [[ "$PKG_MANAGER" == "apt" ]] && deps+=(build-essential python3-dev libffi-dev libssl-dev pkg-config)
    for dep in "${deps[@]}"; do
        if dep_present "$dep"; then
            log "  - $dep already present, skipping"
            continue
        fi
        log "  - installing $dep"
        pkg_install "$dep" || warn "Failed to install $dep, continuing"
    done
}

install_docker_optional() {
    if command -v docker &>/dev/null; then
        log "Docker already installed, skipping"
        return
    fi
    read -r -p "$(printf '\033[1;34m[mergexcybe]\033[0m Install Docker for the vulnerable lab feature? [y/N] ')" reply
    if [[ "$reply" =~ ^[Yy]$ ]]; then
        case "$PKG_MANAGER" in
            apt)    curl -fsSL https://get.docker.com | sh ;;
            dnf)    dnf install -y docker docker-compose-plugin ;;
            pacman) pacman -S --noconfirm docker docker-compose ;;
        esac
        systemctl enable --now docker 2>/dev/null || warn "Could not enable docker service automatically"
    else
        log "Skipping Docker install; the lab launcher will be unavailable."
    fi
}

# ---------------------------------------------------------------------------
# 3. Directory structure
# ---------------------------------------------------------------------------
create_directory_structure() {
    log "Creating MergeXcybe directory structure at ${MERGEXCYBE_HOME}"
    mkdir -p "${MERGEXCYBE_HOME}"/{tools,pytools,payloads/{xss,sqli,lfi,cmd},scripts,encoders,wordlists/{small,medium,large},logs,reports,workflows/{pentest,forensics,reversing}}
    local owner="${SUDO_USER:-$USER}"
    # The tool trees (git checkouts, per-tool virtualenvs) and the toolkit venv stay owned by
    # whoever installed them: re-owning them on every run is slow, and root running git on a
    # checkout owned by someone else fails with "dubious ownership".
    chown "${owner}:${owner}" "${MERGEXCYBE_HOME}" "${MERGEXCYBE_HOME}/tools" "${MERGEXCYBE_HOME}/pytools"
    local dir
    for dir in payloads scripts encoders wordlists logs reports workflows; do
        chown -R "${owner}:${owner}" "${MERGEXCYBE_HOME}/${dir}"
    done
}

# ---------------------------------------------------------------------------
# 4. Payload library (synced from the project's own payload repository)
# ---------------------------------------------------------------------------
sync_payload_library() {
    local target="${MERGEXCYBE_HOME}/payloads/community"
    if [[ -d "$target/.git" ]]; then
        log "Payload library already cloned, pulling latest changes"
        git -C "$target" pull --ff-only || warn "Could not update payload library"
    else
        log "Cloning payload library from ${PAYLOAD_REPO}"
        git clone --depth 1 "$PAYLOAD_REPO" "$target" || warn "Could not clone payload library"
    fi
}

# ---------------------------------------------------------------------------
# 5. Tool manifest processing (skip-if-exists), delegated to the Python core
# ---------------------------------------------------------------------------
install_tools_from_manifests() {
    log "Installing tools from mergexcybe/domains/*.json ..."
    "$VENV_DIR/bin/python" -m mergexcybe.core.installer --pkg-manager "$PKG_MANAGER"
}

# ---------------------------------------------------------------------------
# 6. CLI registration
# ---------------------------------------------------------------------------
venv_is_healthy() {
    # `pip check` is exactly what reports "X requires Y, but you have Z which is incompatible".
    [[ -x "${VENV_DIR}/bin/python" ]] && "${VENV_DIR}/bin/python" -m pip check >/dev/null 2>&1
}

register_cli() {
    if [[ -x "${VENV_DIR}/bin/python" ]]; then
        if [[ "${MERGEXCYBE_RESET_VENV:-0}" == "1" ]]; then
            warn "MERGEXCYBE_RESET_VENV=1 - rebuilding ${VENV_DIR}"
            rm -rf "${VENV_DIR}"
        elif ! venv_is_healthy; then
            warn "The MergeXcybe virtualenv has conflicting packages (older versions installed every Python tool into it)."
            warn "Rebuilding it. Python tools now get their own environments under ${MERGEXCYBE_HOME}/pytools,"
            warn "so any that were in the old shared environment are set up again by the tool installer below."
            rm -rf "${VENV_DIR}"
        fi
    fi

    log "Creating an isolated Python environment at ${VENV_DIR}"
    if [[ ! -x "${VENV_DIR}/bin/python" ]]; then
        if ! python3 -m venv "${VENV_DIR}"; then
            warn "Python venv support is missing; installing the distro package"
            case "$PKG_MANAGER" in
                apt)    pkg_install python3-venv ;;
                dnf)    pkg_install python3 ;;
                pacman) pkg_install python ;;
            esac
            python3 -m venv "${VENV_DIR}"
        fi
    fi

    # '~'-prefixed leftovers ("Ignoring incompletely removed distribution ~ransformers...") are the
    # remains of an interrupted pip run, and pip says they can be deleted.
    find "${VENV_DIR}"/lib/python3*/site-packages -maxdepth 1 -name '~*' -exec rm -rf {} + 2>/dev/null || true

    log "Installing the mergexcybe Python package inside its virtual environment"
    "${VENV_DIR}/bin/python" -m pip install --upgrade pip
    "${VENV_DIR}/bin/python" -m pip install -e "${REPO_DIR}"

    log "Registering the system-wide mergexcybe launcher"
    cat > /usr/local/bin/mergexcybe <<EOF
#!/usr/bin/env bash
export PATH="${VENV_DIR}/bin:/usr/local/bin:/usr/bin:/bin:\$PATH"
exec "${VENV_DIR}/bin/mergexcybe" "\$@"
EOF
    chmod 0755 /usr/local/bin/mergexcybe
}

# ---------------------------------------------------------------------------
# 7. Disclaimer
# ---------------------------------------------------------------------------
show_disclaimer() {
    cat <<'EOF'

==========================================================================
 MergeXcybe Toolkit - Legal & Ethical Use Disclaimer
==========================================================================
 This toolkit installs and orchestrates security testing tools, payloads,
 and vulnerable practice targets. You are solely responsible for obtaining
 explicit, written authorisation before testing any system you do not own.
 The bundled Docker lab (when added) is provided for educational purposes
 only.
==========================================================================

EOF
    read -r -p "Type I AGREE to continue: " agreement
    if [[ "$agreement" != "I AGREE" ]]; then
        err "Agreement not accepted. Exiting."
        exit 1
    fi
}

# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
main() {
    require_root
    show_disclaimer
    detect_distro
    repair_apt_sources
    pkg_update_index
    install_core_deps
    install_docker_optional
    create_directory_structure
    register_cli
    sync_payload_library
    install_tools_from_manifests

    log "Installation complete. Run 'mergexcybe list' to see available tools."
}

main "$@"
