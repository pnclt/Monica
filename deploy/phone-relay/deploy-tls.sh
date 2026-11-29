#!/usr/bin/env bash
# Sourced by deploy-remote.sh. Explicit configs avoid system openssl.cnf
# extensions being duplicated by OpenSSL 1.1.1 req -addext behavior.
tls_backup() {
    local name=$1 directory="$root/private/tls-backups/$run_id"
    mkdir -p "$directory"; chmod 700 "$root/private/tls-backups" "$directory"
    local suffix
    for suffix in .pem -key.pem; do
        [[ ! -f $root/private/$name$suffix ]] || cp -a "$root/private/$name$suffix" "$directory/$name$suffix"
    done
}

tls_extensions_valid() {
    local certificate=$1 ca_expected=$2 metadata label count
    metadata=$(openssl x509 -in "$certificate" -noout -ext basicConstraints,keyUsage,subjectKeyIdentifier,authorityKeyIdentifier 2>/dev/null) || return 1
    for label in 'Basic Constraints' 'Key Usage' 'Subject Key Identifier' 'Authority Key Identifier'; do
        count=$(printf '%s\n' "$metadata" | grep -c "X509v3 $label:" || true)
        [[ $count == 1 ]] || return 1
    done
    printf '%s\n' "$metadata" | grep -Fq "CA:$ca_expected" || return 1
}

tls_key_matches() {
    local certificate=$1 key=$2 certificate_hash key_hash
    certificate_hash=$(openssl x509 -in "$certificate" -pubkey -noout 2>/dev/null | openssl dgst -sha256) || return 1
    key_hash=$(openssl pkey -in "$key" -pubout 2>/dev/null | openssl dgst -sha256) || return 1
    [[ $certificate_hash == "$key_hash" ]]
}

tls_ca_valid() {
    local name=$1 certificate="$root/private/$1.pem"
    [[ -s $certificate && -s $root/private/$name-key.pem ]] || return 1
    tls_extensions_valid "$certificate" TRUE || return 1
    tls_key_matches "$certificate" "$root/private/$name-key.pem" || return 1
    openssl x509 -in "$certificate" -checkend 86400 -noout >/dev/null 2>&1 || return 1
    openssl verify -x509_strict -check_ss_sig -CAfile "$certificate" "$certificate" >/dev/null 2>&1
}

ca() {
    local name=$1 subject=$2 configuration="$root/private/$1-ca.cnf"
    if tls_ca_valid "$name"; then return; fi
    tls_backup "$name"
    if [[ -s $root/private/$name.pem && -s $root/private/$name-key.pem ]] && \
       openssl x509 -in "$root/private/$name.pem" -noout >/dev/null 2>&1; then
        tls_key_matches "$root/private/$name.pem" "$root/private/$name-key.pem" || {
            printf '%s\n' 'Existing CA certificate/key mismatch; refusing to change CA identity' >&2; return 1;
        }
    fi
    if [[ -s $root/private/$name.pem && ! -s $root/private/$name-key.pem ]]; then
        printf '%s\n' 'Existing CA private key missing; refusing a silent key replacement' >&2; return 1
    fi
    if [[ ! -s $root/private/$name-key.pem ]]; then
        openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:3072 -out "$root/private/$name-key.pem" >/dev/null 2>&1 || return 1
    fi
    cat > "$configuration" <<'CA_CONFIG'
[req]
prompt = no
distinguished_name = dn
x509_extensions = ca_extensions
[dn]
CN = supplied-by-subj
[ca_extensions]
subjectKeyIdentifier = hash
authorityKeyIdentifier = keyid:always
basicConstraints = critical,CA:TRUE
keyUsage = critical,keyCertSign,cRLSign
CA_CONFIG
    # Re-sign the public CA certificate using the ORIGINAL key when repairing.
    openssl req -new -x509 -sha256 -days 3650 -key "$root/private/$name-key.pem" \
        -config "$configuration" -extensions ca_extensions -subj "$subject" \
        -out "$root/private/$name.pem" >/dev/null 2>&1 || return 1
    chmod 600 "$root/private/$name-key.pem"
    rm -f "$configuration"
    tls_ca_valid "$name" || { printf '%s\n' 'Explicit CA extension/self-chain validation failed' >&2; return 1; }
    printf 'CA public certificate validated (original private key retained if present): %s\n' "$name"
}

tls_leaf_valid() {
    local name=$1 ca_name=$2 alternatives=$3 certificate="$root/private/$1.pem" item
    [[ -s $certificate && -s $root/private/$name-key.pem ]] || return 1
    tls_extensions_valid "$certificate" FALSE || return 1
    tls_key_matches "$certificate" "$root/private/$name-key.pem" || return 1
    openssl x509 -in "$certificate" -checkend 86400 -noout >/dev/null 2>&1 || return 1
    local -a required_sans verify_args
    IFS=, read -r -a required_sans <<< "$alternatives"
    for item in "${required_sans[@]}"; do
        case "$item" in
            IP:*) verify_args=(-verify_ip "${item#IP:}") ;;
            DNS:*) verify_args=(-verify_hostname "${item#DNS:}") ;;
            *) return 1 ;;
        esac
        openssl verify -x509_strict -CAfile "$root/private/$ca_name.pem" -purpose sslserver \
            "${verify_args[@]}" "$certificate" >/dev/null 2>&1 || return 1
    done
}

leaf() {
    local name=$1 ca_name=$2 subject=$3 alternatives=$4 configuration="$root/private/$1-leaf.cnf"
    if tls_leaf_valid "$name" "$ca_name" "$alternatives"; then return; fi
    tls_backup "$name"
    if [[ ! -s $root/private/$name-key.pem ]]; then
        openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:2048 -out "$root/private/$name-key.pem" >/dev/null 2>&1 || return 1
    fi
    cat > "$configuration" <<LEAF_CONFIG
[req]
prompt = no
distinguished_name = dn
[dn]
CN = supplied-by-subj
[leaf_extensions]
subjectKeyIdentifier = hash
authorityKeyIdentifier = keyid:always,issuer
basicConstraints = critical,CA:FALSE
keyUsage = critical,digitalSignature,keyEncipherment
extendedKeyUsage = serverAuth
subjectAltName = $alternatives
LEAF_CONFIG
    openssl req -new -sha256 -key "$root/private/$name-key.pem" -config "$configuration" \
        -subj "$subject" -out "$root/private/$name.csr" >/dev/null 2>&1 || return 1
    openssl x509 -req -sha256 -days 397 -in "$root/private/$name.csr" \
        -CA "$root/private/$ca_name.pem" -CAkey "$root/private/$ca_name-key.pem" -CAcreateserial \
        -extfile "$configuration" -extensions leaf_extensions -out "$root/private/$name.pem" >/dev/null 2>&1 || return 1
    chmod 600 "$root/private/$name-key.pem"
    rm -f "$root/private/$name.csr" "$configuration"
    tls_leaf_valid "$name" "$ca_name" "$alternatives" || { printf '%s\n' 'Leaf strict chain/extension/key/SAN validation failed' >&2; return 1; }
    printf 'Leaf strict public chain and required SANs verified: %s\n' "$name"
}
