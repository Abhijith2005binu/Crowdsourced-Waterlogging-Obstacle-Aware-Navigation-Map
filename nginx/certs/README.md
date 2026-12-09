# TLS certificates for the SRP production edge (nginx)

Place your site certificate and private key here:

- `srp.crt`  — server certificate (full chain if intermediates are used)
- `srp.key`  — matching private key (unencrypted or nginx will fail to start)

They are mounted read-only at `/etc/nginx/certs` inside the nginx container and referenced by `nginx/prod.conf`.

## Generate a self-signed certificate (development / testing only)

```bash
openssl req -x509 -newkey rsa:2048 \
  -keyout nginx/certs/srp.key \
  -out    nginx/certs/srp.crt \
  -days 365 -nodes \
  -subj "/CN=srp.example.com/O=SRP"
chmod 600 nginx/certs/srp.key
```

For production, replace these with a certificate from a CA (e.g. Let's Encrypt via certbot).
