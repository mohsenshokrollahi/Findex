# Findex user manual

This is the same text as the Help page in the app. Each person sees only the parts for their role there.

- [Signing in](#signing-in)
- [Asking questions](#asking-questions)
- [History](#history)
- [Your account](#your-account)
- [Overview](#overview)
- [Data sources](#data-sources)
- [Models](#models)
- [People](#people)
- [Search index](#search-index)
- [Settings](#settings)
- [Access](#access)
- [Approvals](#approvals)
- [Audit log](#audit-log)
- [Sensitive text](#sensitive-text)
- [Excluded files](#excluded-files)
- [Personal data](#personal-data)
- [Retention](#retention)

## Signing in

Your administrator gives you a username and a first password.

### Sign in

1. Open the Findex address in your browser.
2. Enter your username and password, then select Sign in.

### Two-step sign-in

Administrators and data security officers also need a 6-digit code. The first time, scan the picture on the screen with an authenticator app, such as Microsoft Authenticator or Google Authenticator, and enter the code it shows. After that, Findex asks for a current code each time you sign in. A code works once.

### If you can't sign in

- After 5 wrong passwords within 15 minutes your account is locked for 15 minutes. Wait, then try again.
- If you forgot your password, ask an administrator for a new one.
- If you lost your phone, the person who runs the server can let you set up the code again.

### If the browser warns about the certificate

Your organisation may use its own certificate for Findex. Ask IT to install it on your computer. Don't get used to clicking past the warning.

## Asking questions

Findex looks through the documents you have access to and answers from what it finds.

### Ask a question

1. Type your question in your own words and press Enter. Use Shift and Enter for a new line.
2. Matching documents appear on the right within moments. The answer follows, a few words at a time.
3. Ask a follow-up question in the same box. Findex remembers the conversation.
4. Select New question to start a new subject.

### Check the sources

The yellow numbers in an answer show where each part came from. Select a number to see the source on the right, then Open passage to read it in the document with the passage marked. A language model can be wrong, so check the source before you rely on an answer.

### What the labels mean

- Well, partly or weakly supported: an estimate of how well the sources back the answer. It is not a guarantee.
- Sentences without a source: parts of the answer that name no source. Treat them with care.
- Stopped before it was complete: the answer was cut off, by you or by a problem.

### Get better answers

- Ask one thing at a time, with the words your documents use.
- Put exact words between double quotes to find only passages that contain them.
- If nothing is found, the document may not be in Findex, or you may not have access to it.

### Do more with an answer

- Stop ends an answer early.
- Helpful and Not helpful tell your administrators how well Findex works.
- PDF and CSV save the question, the answer and its sources.
- If there is a choice of models at the top, a smaller one is faster and a larger one usually writes better answers.

## History

Your earlier conversations. Other people, including administrators, can't open them here.

### Use your history

- Select a question to read it again or continue it.
- Delete removes one conversation, and Delete all removes everything. This can't be undone.
- Conversations you haven't used for a year are removed. Your organisation can choose another period.

### Hidden answers

If you lose access to a document, or it is removed, answers that used it are hidden.

## Your account

See your role and groups, and change your password.

### Change your password

1. Select your name at the bottom of the menu.
2. Enter your current password, then a new one of 12 to 128 characters, twice.
3. Select Change password. You are signed out on every device.

## Overview

Shows whether Findex is healthy: documents, waiting work, problems, models and use.

### What to look at

- Red messages at the top need attention: a source that can't be read or a model that isn't answering.
- Work that failed was tried several times. Fix the cause, then select Try again.
- Files not indexed lists files that are damaged, protected with a password, scanned without text, too large or of an unsupported type.

### Supported files

PDF, Word (docx), Excel (xlsx), PowerPoint (pptx), Markdown, plain text, CSV and JSON. Findex doesn't read text in pictures or scans.

## Data sources

The places Findex reads documents from. It only reads and never changes the originals.

### Add a folder on the server

1. Ask the person who runs the server to put the documents in the shared documents folder, by default /srv/findex/documents.
2. Select Add source, give it a name and keep Folder on this server.
3. Enter the folder. The documents folder itself is /data, so its subfolder hr is /data/hr.
4. Select Add source. The first scan starts at once.
5. Ask a data security officer to give a group access. Until then nobody can search it.

### Add a Windows share, NFS share or FTP server

- Windows share (SMB): enter the server, the share and an account that can only read.
- NFS share: the person who runs the server mounts it below the documents folder first. Then enter that path.
- FTP: keep encryption (FTPS) on, unless the server doesn't support it.

### Manage a source

- Scan now looks for changes at once.
- Test connection and Check permissions find out why a source can't be read.
- Check index compares the documents with the search index and repairs differences.
- Pause stops scanning. Documents already indexed stay searchable.
- Delete removes its documents from Findex, not from the original place.

### When you change the location

A source that points to another place loses its sharing, so that nobody sees the new documents by accident. Data security has to share it again.

## Models

Language models run on your own server. One finds matching text and comes with Findex. You upload the one that writes answers.

### Upload a model

1. Download an instruction-tuned model as a single GGUF file from a publisher you trust, and read its licence. On a server without a graphics card, 1 to 3 billion parameters in Q4 quality is a good start.
2. Select Upload a model and choose the file. Findex shows how much this server has memory for.
3. Enter a name and the licence, then select Upload. Keep the page open.
4. If the upload breaks off, choose the same file again. It continues where it stopped.
5. Findex checks the file and loads the model. It appears in the list when it's ready.

### Change a model

- If it doesn't answer, use: another model that takes over.
- Creativity: keep it low for answers that stay close to the documents.
- Context: how much text the model reads at once. More needs more memory.
- Switch off hides a model without removing it.

## People

Accounts, their role, and the groups that decide which documents they can find.

### Create an account

1. Select New account and enter a username.
2. Select Generate for a strong password, and give it to the person privately.
3. Choose the role and groups, then select Create account.

### Roles

- User: asks questions and reads documents shared with their groups.
- Power user: the same, plus search details and saved searches for tools that use the API.
- Administrator: also manages sources, models, accounts and settings.
- Data security: also decides who sees which documents, and reads the audit log. Nobody can be both administrator and data security.

### Why some changes wait

Administrators can't open restricted documents by changing an account. Joining a restricted group, becoming a data security officer, and a new password for a member of a restricted group all wait until a data security officer approves them.

## Search index

The index makes documents searchable. You rarely need this page.

### Rebuild the index

1. Select Build a new index. Searches keep using the current one.
2. Wait until all documents are covered.
3. Select Use this index. The previous one is kept for a while, so you can go back.

## Settings

The usual answer model, the text of the sign-in page and limits.

### Good to know

- Everyone who can open the address can read the sign-in page, so put nothing secret there.
- If answers are cut off on a slow server, allow more time for one answer.
- Shorter sign-in times are safer on shared computers.

## Access

Decides which groups can find and read which documents. Everything is private until you share it here.

### Share a source

1. Find the source in the list and select Change.
2. Choose one or more groups, then select Save. People who lose access stop finding the documents at once. New access starts within moments, or a few minutes for a large source.

### Rules for folders

Add a folder rule to treat one folder differently. The most specific rule counts: a rule for a document, then the deepest folder, then the source. A folder rule replaces the source's groups; it doesn't add to them.

### Open and restricted groups

Administrators can add people to an open group. For a restricted group they have to ask you. New groups are restricted.

## Approvals

Requests from administrators that would give somebody more access.

### Decide

- Check with the person or their manager when a request surprises you.
- A new password for somebody in a restricted group would let the administrator sign in as that person. Approve it only when the person asked for it.
- Approve and Reject take effect at once and are written to the audit log.

## Audit log

Records sign-ins, opened documents, questions, changes and refused actions.

### Search and export

- Filter by kind, result and date. Times are in UTC.
- Export CSV saves up to 50,000 entries that match the filters.

### Text of questions

The log notes that somebody asked something, not what. You can switch on the text on the Retention page. Tell people when you do.

## Sensitive text

Protects parts of documents by what they say, using regular expressions.

### Two ways

- Show only to one group: matching passages stay hidden from everyone else.
- Remove for everyone: matching text is replaced before Findex stores it.
- Try a pattern on a few documents first. Patterns only find what they describe, so use access rules for documents that are sensitive as a whole.

## Excluded files

Files that must never be indexed, whatever source they are in.

### Write patterns

- `*.key` matches every file that ends in .key.
- `**/private/**` matches everything in a folder named private.
- `hr/disciplinary/**` matches one folder in every source.
- Excluded files leave search as soon as you save.

## Personal data

For people who ask what Findex keeps about them, or want it erased.

### Handle a request

- Export data saves a file with everything Findex keeps about the person.
- Erase data removes their conversations, feedback and saved searches. The account and the audit log stay.
- Backups still hold erased data until they are deleted.

## Retention

How long conversations and audit entries are kept.

### Good to know

- Conversations count from the last time they were used.
- The audit log is removed by whole months, once every entry in a month is old enough.
- Removal happens once a day.
