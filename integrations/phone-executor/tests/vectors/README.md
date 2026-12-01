# Public TEST-ONLY interoperability vectors

Every private key here is intentionally public test data. Never load these keys in production. The Skill ZIP excludes this entire tests directory.

Fixed JSON bytes, fixed RSA keys and RS256 signatures permit cross-runtime verification. The OAEP SHA256/MGF1-SHA256 ciphertext was generated once with secure randomness and is frozen as a decryption vector; production encryption remains randomized. Use `now=2000000000` for time checks. Keys are RSA-3072 SPKI/PKCS8; fingerprint uses SHA256 of DER SPKI.
