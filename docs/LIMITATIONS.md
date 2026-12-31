# Known limits

## Not tested yet

- **Installing on a real Ubuntu server, and running in Docker.** This version was built on a Mac without Docker. There, all
  parts ran together as ordinary programs, the installer was rehearsed with a stand-in for Docker, and the Compose files
  were checked for validity. The container images have never been built or started. Install on a test server first.
- Graphics cards, virus scanner, monitoring.
- Real Windows file servers and NFS servers.
- Many users at once, and more than a few documents. Speed at scale is unknown.
- No independent security test has been done.

## Answers

- **Small models make mistakes.** They may leave out sources or answer from their own memory. Findex then shows that
  sentences have no source and rates the support as weak. People should read the source before relying on an answer.
- One answer is written at a time; other people wait. Without a graphics card, an answer can take from several seconds to
  minutes.
- Long answers are cut off at the model's maximum length.

## Documents

- Scanned pages without text are not read (no OCR). Old Office formats, email and images are not supported.
- Changes are found at the next scan, or at once with Scan now.
- Permissions of the original folders are not copied.
- The matching model works best with English. Other languages need another embedding model and a rebuilt index.

## Operation

- Everything runs on one server. If it stops, Findex stops.
- Backups interrupt the service.
- A backup can only be restored on the same type of processor.
- Traffic to the model servers inside Docker is not encrypted; that network has no way out of the server.
- Whoever has `sudo` on the server can read everything.

## Left out of the original specification

- Sign-in with Microsoft Entra ID.
- A page for saved searches (they work through the API).
- Tracing and central logs (OpenTelemetry, Loki, Tempo). Logs are available through `findex logs`.
- Running on several servers or Kubernetes.
- The performance and load experiments (S1 to S6), and the specification's target of about 500 automated tests. There are
  fewer, listed in the security review and in `tests/`.
