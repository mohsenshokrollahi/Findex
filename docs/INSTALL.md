# Installing and running Findex

For the person who looks after the server. All commands run on the server.

- [Before you start](#before-you-start)
- [Install](#install)
- [First day](#first-day)
- [Everyday commands](#everyday-commands)
- [Backups](#backups)
- [Updates](#updates)
- [Certificates and addresses](#certificates-and-addresses)
- [Documents and network shares](#documents-and-network-shares)
- [Security checklist](#security-checklist)
- [When something doesn't work](#when-something-doesnt-work)
- [Optional parts](#optional-parts)

## Before you start

| | Needed | Better |
|---|---|---|
| System | Ubuntu 22.04 or 24.04, 64-bit Intel, AMD or ARM | 24.04 on Intel or AMD |
| Memory | 6 GB | 8 GB, or 16 GB for a 7-billion-parameter model |
| Processor | 2 cores | 4 or more; answers get faster with more cores |
| Disk | 20 GB free | plus room for models, and backups |
| Network | Port 443 reachable by users; internet during installation and updates | a DNS name for the server |

Findex doesn't need the internet once it is installed.

**Encrypt the disk** when you install Ubuntu (LUKS) or in your virtualisation platform. Findex encrypts stored passwords
and its backups, but the database and the search index hold document text that only disk encryption protects.

## Install

```bash
tar -xzf findex-1.0.0.tar.gz
cd findex-1.0.0
sudo ./install.sh --host findex.example.com
```

| Option | Meaning |
|---|---|
| `--host NAME` | The name or IP address people type in the browser. Without it: the server's IP address |
| `--documents DIR` | Folder with documents. Default `/srv/findex/documents` |
| `--port NUMBER` | HTTPS port. Default 443 |
| `--cert FILE --key FILE` | Your organisation's certificate, with its chain, and key |
| `--yes` | Continue after warnings, for unattended installation |

The first installation takes 5 to 15 minutes, mostly downloads. If it stops, read the message, fix the cause and run the
same command again: it continues with the passwords it already made.

What it creates:

| Place | Contents |
|---|---|
| `/opt/findex` | The program. `deploy/.env` and `deploy/private` hold passwords and keys (root only) |
| `/etc/findex` | Backup password, and the authority that signs the certificates (root only) |
| `/srv/findex/documents` | Documents. Findex reads this folder and never writes to it |
| `/var/backups/findex` | Backups |
| `/root/findex-first-passwords.txt` | First sign-in names and passwords. Delete it once you have stored them |
| Docker volumes `findex_*` | Database, search index, models |

Findex starts by itself when the server restarts.

## First day

1. Show the first passwords, store them in a password manager, then delete the file.
   ```bash
   sudo cat /root/findex-first-passwords.txt
   sudo rm /root/findex-first-passwords.txt
   ```
2. Open the address and sign in as `admin`. Set up an authenticator app with the picture on the screen, then change the
   password on the account page.
3. Do the same as `security`, preferably with another person. This account decides who sees which documents. One person
   holding both accounts defeats the separation.
4. **Add an answer model.** Download a GGUF file on your own computer. A good start for 8 GB of memory is
   [Qwen2.5 1.5B Instruct](https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/main/qwen2.5-1.5b-instruct-q4_k_m.gguf)
   (1.1 GB, Apache 2.0 licence). As `admin`, open Models and select Upload a model.
5. **Add documents.** Copy a folder and let Findex read it:
   ```bash
   sudo cp -r /path/to/handbook /srv/findex/documents/
   sudo chmod -R a+rX /srv/findex/documents/handbook
   ```
   As `admin`, open Data sources, select Add source and enter `/data/handbook`.
6. **Share them.** As `security`, open Access and choose the groups that may find this source. Until then nobody can.
7. As `admin`, add accounts on the People page.

## Everyday commands

| Command | What it does |
|---|---|
| `sudo findex status` | Shows what is running and tests the whole chain |
| `sudo findex logs` or `sudo findex logs worker` | Follows the log |
| `sudo findex stop`, `start`, `restart` | |
| `sudo findex backup` | Makes an encrypted backup |
| `sudo findex restore FILE` | Replaces all data with a backup |
| `sudo findex reset-mfa NAME` | Lets somebody set up their authenticator again. Check who is asking first |
| `sudo findex verify-audit` | Checks that nobody altered the audit log |
| `sudo findex renew-certs [HOST]` | Makes new certificates |
| `sudo findex uninstall` | Removes Findex. Asks separately before it deletes data |

## Backups

```bash
sudo findex backup                      # everything, to /var/backups/findex
sudo findex backup --without-models     # smaller; you can upload models again
sudo findex backup /mnt/backup          # another folder
```

Findex stops while the backup runs and starts again afterwards, also if the backup fails.

- **Keep the backup password somewhere else.** It is in `/etc/findex/backup.key`. Without it a backup can't be opened.
- **Copy backups to another machine.** Old ones are not deleted automatically.
- **Back up the documents folder separately.** It is not included.
- Erased personal data stays in older backups until you delete them.

For a backup every night at 2:30, run `sudo crontab -e` and add:

```
30 2 * * * /usr/local/bin/findex backup --without-models >> /var/log/findex-backup.log 2>&1
```

**Restore** on the same server: `sudo findex restore /var/backups/findex/FILE`. **On a new server** with the same type of
processor: install Findex there, put the old backup password in a file, then:

```bash
sudo FINDEX_BACKUP_PASSWORD_FILE=/root/old-backup.key findex restore FILE
```

The restore needs free disk space for a second copy of the data while it runs. Try a restore on a test server before you
depend on your backups.

## Updates

Unpack the new package and run its `install.sh`. It makes a backup, keeps all data and settings, and restarts Findex:

```bash
tar -xzf findex-1.1.0.tar.gz && cd findex-1.1.0 && sudo ./install.sh
```

To go back, run the older package's `install.sh` and restore the backup made before the update. Keep Ubuntu itself updated
with `sudo apt update && sudo apt upgrade`.

## Certificates and addresses

Without your own certificate, Findex makes one, and browsers warn until they trust its authority. Copy
`/etc/findex/ca/ca.crt` to the computers and install it as a trusted root authority (Windows: group policy; Mac: Keychain
Access; Firefox: its own certificate settings). Never copy `ca.key`.

With a certificate from your organisation: `sudo ./install.sh --cert fullchain.pem --key key.pem`. Run it again with the
new files before the certificate expires.

Findex's own certificates last 820 days, and `findex status` warns 30 days before the end. If the server gets another name or
address: `sudo findex renew-certs new-name.example.com`.

## Documents and network shares

- The documents folder is `/data` inside Findex, so `/srv/findex/documents/hr` is `/data/hr`.
- **Windows share or FTP:** add it on the Data sources page with an account that can only read. To allow only
  certain file servers, list them in `/opt/findex/deploy/.env` as `ES_SOURCE_HOST_ALLOWLIST=files.example.com,10.0.5.0/24`, then
  `sudo findex start`.
- **NFS:** mount it below the documents folder, and enter the matching `/data` path as an NFS source:
  ```bash
  sudo apt install nfs-common
  sudo mkdir /srv/findex/documents/projects
  echo 'fileserver:/export/projects /srv/findex/documents/projects nfs ro,_netdev 0 0' | sudo tee -a /etc/fstab
  sudo mount -a
  ```

Permissions on the original folders are **not** copied. Only the groups set on the Access page count.

## Security checklist

- [ ] The disk is encrypted.
- [ ] The first passwords are changed and `/root/findex-first-passwords.txt` is gone.
- [ ] `admin` and `security` belong to different people.
- [ ] Only your own network can reach the server. **Docker opens the port itself, so `ufw` rules don't block it.** Limit
      access in the network firewall, or in the `DOCKER-USER` chain.
- [ ] Backups are copied elsewhere, with the backup password in a third place, and a restore has been tried.
- [ ] Only trusted people can use `sudo` or Docker on the server. Both give access to everything in Findex.
- [ ] An independent security test has been done before confidential documents go in.

## When something doesn't work

| Problem | What to do |
|---|---|
| The installer can't download | Check internet access. Behind a proxy, set it up for apt, Docker and `curl` first |
| "Port 443 is already used" | `sudo ss -ltnp 'sport = :443'` shows by what. Stop it or use `--port 8443` |
| "Findex did not become ready" | `sudo findex status`, then `sudo findex logs` with the name of the part that isn't healthy |
| A source shows "can't be read" | `sudo chmod -R a+rX` on its folder; check the path starts with `/data` |
| Nobody finds a new source | Data security has to share it on the Access page |
| Answers are very slow | Use a smaller model, or more processor cores. The first answer after a pause also loads the model |
| A model doesn't fit | The Models page shows how much memory is free. Choose a smaller file |
| Locked out of an account | Wait 15 minutes, or let an administrator set a new password |
| Lost phone | `sudo findex reset-mfa NAME` |

## Optional parts

These are included but **have not been tested**.

**Virus scanner and monitoring.** Add to `/opt/findex/deploy/.env`, then `sudo findex start`:

```
FINDEX_PROFILES=antivirus,monitoring
ES_CLAMAV_HOST=clamav
```

The scanner needs about 1.5 GB more memory and an Intel or AMD processor. While it is switched on but not running, files are
not indexed. Grafana answers on `http://127.0.0.1:3001` of the server only (user `admin`, password `GRAFANA_PASSWORD` in the
same file); reach it with `ssh -L 3001:127.0.0.1:3001 you@server`.

**Servers with a graphics card.** Install the NVIDIA driver and Container Toolkit, put models in
`/opt/findex/deploy/models/embedding`, `reranker` and `generation`, and set these in `.env` before the first start:

```
FINDEX_GPU=true
FINDEX_TEI_IMAGE=ghcr.io/huggingface/text-embeddings-inference:1.9@sha256:02864b69c15e4f247b8306b0be8801d6800fed97702185fb19d98170e956fab1
ES_TEI_RERANK_URL=http://tei-rerank:8080
ES_VLLM_URL=http://vllm:8000
ES_GENERATION_MODEL=name-of-your-model
ES_EMBEDDING_MODEL=BAAI/bge-m3
ES_EMBEDDING_DIMENSION=1024
```
