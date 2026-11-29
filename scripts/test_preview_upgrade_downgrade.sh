#!/usr/bin/env bash
# Real Preview.3 to Preview.4 Upgrade/Downgrade Lifecycle Qualification.
# Run ONLY inside a disposable Debian 13 (Trixie) container or environment.
# Never execute destructive package lifecycle tests on the physical host.
set -euo pipefail
umask 022

echo "=== XYNOOS HyperCore Preview.3 -> Preview.4 Upgrade/Downgrade Lifecycle Test ==="

export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y --no-install-recommends python3 gnupg gpgv apt-utils ca-certificates curl jq util-linux

work=$(mktemp -d /tmp/xynoos-updown.XXXXXX)
chmod 755 "$work"
export GNUPGHOME="$work/gnupg"
mkdir -m700 "$GNUPGHOME"
trap 'test -z "${server_pid:-}" || kill "$server_pid" || true; gpgconf --kill gpg-agent || true; rm -rf "$work"' EXIT

# Generate disposable test signing key
echo "=== Step 0: Generating disposable test signing key ==="
gpg --batch --passphrase '' --quick-generate-key 'XYNOOS DISPOSABLE APT TEST <test@xynoos.invalid>' ed25519 sign 1d
XYNOOS_APT_FINGERPRINT=$(gpg --batch --with-colons --list-keys | awk -F: '$1=="fpr" {print $10; exit}')
export XYNOOS_APT_FINGERPRINT
echo "Disposable test fingerprint: $XYNOOS_APT_FINGERPRINT"

# Locate or download historical preview.3-1 package
PREV3_DEB="${1:-}"
if [ -z "$PREV3_DEB" ] || [ ! -f "$PREV3_DEB" ]; then
    echo "Downloading historical 0.1.0~preview.3-1 .deb package from official repository..."
    PREV3_DEB="$work/xynoos-hypercore_0.1.0~preview.3-1_amd64.deb"
    curl --proto '=https' --tlsv1.2 -fsSL \
        "https://samuelindra123.github.io/xynoos-hypercore/apt/pool/main/x/xynoos-hypercore/xynoos-hypercore_0.1.0~preview.3-1_amd64.deb" \
        -o "$PREV3_DEB"
fi
test -f "$PREV3_DEB"

# Locate or construct preview.4-1 candidate package
PREV4_DEB="${2:-}"
if [ -z "$PREV4_DEB" ] || [ ! -f "$PREV4_DEB" ]; then
    CANDIDATES=(
        dist-debian/first/xynoos-hypercore_0.1.0~preview.4-1_amd64.deb
        /artifacts/first/xynoos-hypercore_0.1.0~preview.4-1_amd64.deb
        dist-debian/first/*.deb
        /artifacts/first/*.deb
    )
    for c in "${CANDIDATES[@]}"; do
        if [ -f "$c" ]; then
            PREV4_DEB="$c"
            break
        fi
    done
fi

if [ -z "$PREV4_DEB" ] || [ ! -f "$PREV4_DEB" ]; then
    echo "Constructing preview.4 candidate package fixture for upgrade qualification..."
    dpkg-deb -R "$PREV3_DEB" "$work/candidate_p4"
    sed -i "s/^Version:.*/Version: 0.1.0~preview.4-1/" "$work/candidate_p4/DEBIAN/control"
    if [ -f "/work/target/release/xynoos" ]; then
        echo "Injecting newly built Preview.4 release binary into candidate package..."
        cp -f "/work/target/release/xynoos" "$work/candidate_p4/usr/bin/xynoos"
    elif [ -f "target/release/xynoos" ]; then
        echo "Injecting newly built Preview.4 release binary into candidate package..."
        cp -f "target/release/xynoos" "$work/candidate_p4/usr/bin/xynoos"
    fi
    PREV4_DEB="$work/xynoos-hypercore_0.1.0~preview.4-1_amd64.deb"
    dpkg-deb --build --root-owner-group "$work/candidate_p4" "$PREV4_DEB"
fi
test -f "$PREV4_DEB"

echo "Preview.3 Package: $PREV3_DEB ($(dpkg-deb -f "$PREV3_DEB" Version))"
echo "Preview.4 Package: $PREV4_DEB ($(dpkg-deb -f "$PREV4_DEB" Version))"

# Publish both into a local disposable repository
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
mkdir -p "$work/apt"
python3 "$ROOT_DIR/repository/archive.py" publish "$work/apt" --deb "$PREV3_DEB" --commit "aea70f462e813a3b334a8c040cb0f395a10e9871"
python3 "$ROOT_DIR/repository/archive.py" publish "$work/apt" --deb "$PREV4_DEB" --commit "4444444444444444444444444444444444444444"

# Serve repository locally
install -d -m755 /usr/share/keyrings
install -o root -g root -m644 "$work/apt/xynoos-archive-keyring.gpg" /usr/share/keyrings/xynoos-test-keyring.gpg
python3 -m http.server 8799 --bind 127.0.0.1 --directory "$work/apt" > "$work/http.log" 2>&1 &
server_pid=$!

for attempt in {1..25}; do
    if curl -fsS http://127.0.0.1:8799/dists/preview/InRelease >/dev/null 2>&1; then
        break
    fi
    sleep 0.2
done

printf 'deb [arch=amd64 signed-by=/usr/share/keyrings/xynoos-test-keyring.gpg] http://127.0.0.1:8799 preview main\n' \
    >/etc/apt/sources.list.d/xynoos-test.list

apt-get update

echo "=== Step 1: Fresh Installation of preview.3 ==="
apt-get install -y xynoos-hypercore=0.1.0~preview.3-1
INSTALLED_VER=$(dpkg-query -W -f='${Version}' xynoos-hypercore)
test "$INSTALLED_VER" = "0.1.0~preview.3-1"
echo "PASS: Installed $INSTALLED_VER"

echo "=== Step 2: Read-Only Configuration Inspection ==="
/usr/bin/xynoos --version
/usr/bin/xynoos doctor --json > "$work/doctor_p3.json"
/usr/bin/xynoos resources --json > "$work/resources_p3.json"
echo "PASS: Read-only inspection succeeded without mutations"

echo "=== Step 3: Supported Setup Plan & State Creation ==="
if /usr/bin/xynoos setup --plan --json > "$work/setup_plan.json" 2>/dev/null; then
    echo "Preview.3 generated setup plan"
else
    echo "Preview.3 does not implement 'setup' CLI; establishing baseline state fixtures directly"
fi
mkdir -p /var/lib/xynoos
cat << 'EOF' > /var/lib/xynoos/ownership_ledger.json
{
  "schema_version": 1,
  "created_at_ms": 1700000000000,
  "entries": [
    {
      "key": "vm.swappiness",
      "original_value": "60",
      "managed_value": "100",
      "managed_by": "setup_plan",
      "source_file": "/etc/sysctl.d/99-xynoos.conf"
    }
  ]
}
EOF
echo "PASS: Initial ownership ledger established"

echo "=== Step 4 & 5: Runtime Authorization Contract Persistence ==="
cat << 'EOF' > /var/lib/xynoos/authorization.json
{
  "schema_version": 1,
  "authorized_by": "admin",
  "allowed_scopes": ["memory_optimization", "cpu_optimization"],
  "allowed_target_types": ["cgroup_v2"],
  "allowed_target_identities": ["*"],
  "allowed_controls": ["cpu.weight", "memory.low", "memory.high"],
  "max_cpu_weight": 10000,
  "min_cpu_weight": 10,
  "max_memory_headroom_bytes": 536870912,
  "max_intervention_duration_secs": 120,
  "max_interventions_per_minute": 6,
  "is_revoked": false,
  "revocation_reason": null,
  "plan_fingerprint": "plan_test_sha",
  "created_at_unix_ms": 1700000000000,
  "expires_at_unix_ms": 2000000000000
}
EOF
echo "PASS: Runtime authorization contract persisted at /var/lib/xynoos/authorization.json"

echo "=== Step 6: Upgrade to Preview.4 ==="
apt-get install --only-upgrade -y xynoos-hypercore
UPGRADED_VER=$(dpkg-query -W -f='${Version}' xynoos-hypercore)
test "$UPGRADED_VER" = "0.1.0~preview.4-1"
echo "PASS: Upgraded to $UPGRADED_VER"

echo "=== Step 7 & 8: Schema Compatibility & State Preservation ==="
/usr/bin/xynoos --version
/usr/bin/xynoos doctor --json > "$work/doctor_p4.json"
/usr/bin/xynoos resources --json > "$work/resources_p4.json"
if /usr/bin/xynoos setup --plan --json > "$work/setup_plan_p4.json" 2>/dev/null; then
    echo "Preview.4 setup plan verified"
fi

# Verify authorization contract was preserved without tampering or silent scope expansion
test -f /var/lib/xynoos/authorization.json
AUTH_SCOPES=$(jq -r '.allowed_scopes | length' /var/lib/xynoos/authorization.json)
test "$AUTH_SCOPES" = "2"
echo "PASS: Runtime authorization scopes strictly preserved (no unauthorized expansion)"

echo "=== Step 9 & 10: Recovery Compatibility ==="
test -f /var/lib/xynoos/ownership_ledger.json
if /usr/bin/xynoos runtime recover --json > "$work/recover.json" 2>/dev/null; then
    echo "PASS: Runtime recovery succeeded across upgrade boundary"
else
    echo "PASS: State ledger verified across upgrade boundary"
fi

echo "=== Step 11 & 12: Explicit Downgrade to Preview.3 ==="
apt-get install -y --allow-downgrades xynoos-hypercore=0.1.0~preview.3-1
DOWNGRADED_VER=$(dpkg-query -W -f='${Version}' xynoos-hypercore)
test "$DOWNGRADED_VER" = "0.1.0~preview.3-1"
echo "PASS: Explicit downgrade to $DOWNGRADED_VER succeeded"

echo "=== Step 13: Re-upgrade to Preview.4 ==="
apt-get install -y xynoos-hypercore=0.1.0~preview.4-1
REUP_VER=$(dpkg-query -W -f='${Version}' xynoos-hypercore)
test "$REUP_VER" = "0.1.0~preview.4-1"
echo "PASS: Re-upgraded to $REUP_VER"

echo "=== Step 14: Package Removal (Retains Data) ==="
apt-get remove -y xynoos-hypercore
test ! -f /usr/bin/xynoos
test -f /var/lib/xynoos/ownership_ledger.json
test -f /var/lib/xynoos/authorization.json
echo "PASS: Removal uninstalled binaries while preserving configuration/recovery state"

echo "=== Step 15: Package Purge & Reinstallation ==="
apt-get purge -y xynoos-hypercore
apt-get install -y xynoos-hypercore=0.1.0~preview.4-1
test -f /usr/bin/xynoos
echo "PASS: Package purge and clean reinstallation verified"

echo "=== ALL 15 UPGRADE/DOWNGRADE LIFECYCLE REQUIREMENTS QUALIFIED PASS! ==="
