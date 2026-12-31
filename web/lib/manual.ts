/** The user manual. The Help page shows it, and `npm run manual` writes the same text to docs/USER-MANUAL.md. */
export type Section = { h: string; text?: string; steps?: string[]; list?: string[] };
export type Module = { id: string; title: string; path: string; needs?: string; intro: string; sections: Section[] };

export const MANUAL: Module[] = [
  {
    id: "sign-in", title: "Signing in", path: "/login", intro: "Your administrator gives you a username and a first password.",
    sections: [
      { h: "Sign in", steps: ["Open the Findex address in your browser.", "Enter your username and password, then select Sign in."] },
      { h: "Two-step sign-in", text: "Administrators and data security officers also need a 6-digit code. The first time, scan the picture on the screen with an authenticator app, such as Microsoft Authenticator or Google Authenticator, and enter the code it shows. After that, Findex asks for a current code each time you sign in. A code works once." },
      { h: "If you can't sign in", list: ["After 5 wrong passwords within 15 minutes your account is locked for 15 minutes. Wait, then try again.", "If you forgot your password, ask an administrator for a new one.", "If you lost your phone, the person who runs the server can let you set up the code again."] },
      { h: "If the browser warns about the certificate", text: "Your organisation may use its own certificate for Findex. Ask IT to install it on your computer. Don't get used to clicking past the warning." },
    ],
  },
  {
    id: "ask", title: "Asking questions", path: "/", needs: "search", intro: "Findex looks through the documents you have access to and answers from what it finds.",
    sections: [
      { h: "Ask a question", steps: ["Type your question in your own words and press Enter. Use Shift and Enter for a new line.", "Matching documents appear on the right within moments. The answer follows, a few words at a time.", "Ask a follow-up question in the same box. Findex remembers the conversation.", "Select New question to start a new subject."] },
      { h: "Check the sources", text: "The yellow numbers in an answer show where each part came from. Select a number to see the source on the right, then Open passage to read it in the document with the passage marked. A language model can be wrong, so check the source before you rely on an answer." },
      { h: "What the labels mean", list: ["Well, partly or weakly supported: an estimate of how well the sources back the answer. It is not a guarantee.", "Sentences without a source: parts of the answer that name no source. Treat them with care.", "Stopped before it was complete: the answer was cut off, by you or by a problem."] },
      { h: "Get better answers", list: ["Ask one thing at a time, with the words your documents use.", "Put exact words between double quotes to find only passages that contain them.", "If nothing is found, the document may not be in Findex, or you may not have access to it."] },
      { h: "Do more with an answer", list: ["Stop ends an answer early.", "Helpful and Not helpful tell your administrators how well Findex works.", "PDF and CSV save the question, the answer and its sources.", "If there is a choice of models at the top, a smaller one is faster and a larger one usually writes better answers."] },
    ],
  },
  {
    id: "history", title: "History", path: "/history", needs: "conversation.manage", intro: "Your earlier conversations. Other people, including administrators, can't open them here.",
    sections: [
      { h: "Use your history", list: ["Select a question to read it again or continue it.", "Delete removes one conversation, and Delete all removes everything. This can't be undone.", "Conversations you haven't used for a year are removed. Your organisation can choose another period."] },
      { h: "Hidden answers", text: "If you lose access to a document, or it is removed, answers that used it are hidden." },
    ],
  },
  {
    id: "account", title: "Your account", path: "/account", intro: "See your role and groups, and change your password.",
    sections: [{ h: "Change your password", steps: ["Select your name at the bottom of the menu.", "Enter your current password, then a new one of 12 to 128 characters, twice.", "Select Change password. You are signed out on every device."] }],
  },
  {
    id: "overview", title: "Overview", path: "/admin/dashboard", needs: "dashboard.view", intro: "Shows whether Findex is healthy: documents, waiting work, problems, models and use.",
    sections: [
      { h: "What to look at", list: ["Red messages at the top need attention: a source that can't be read or a model that isn't answering.", "Work that failed was tried several times. Fix the cause, then select Try again.", "Files not indexed lists files that are damaged, protected with a password, scanned without text, too large or of an unsupported type."] },
      { h: "Supported files", text: "PDF, Word (docx), Excel (xlsx), PowerPoint (pptx), Markdown, plain text, CSV and JSON. Findex doesn't read text in pictures or scans." },
    ],
  },
  {
    id: "sources", title: "Data sources", path: "/admin/sources", needs: "source.manage", intro: "The places Findex reads documents from. It only reads and never changes the originals.",
    sections: [
      { h: "Add a folder on the server", steps: ["Ask the person who runs the server to put the documents in the shared documents folder, by default /srv/findex/documents.", "Select Add source, give it a name and keep Folder on this server.", "Enter the folder. The documents folder itself is /data, so its subfolder hr is /data/hr.", "Select Add source. The first scan starts at once.", "Ask a data security officer to give a group access. Until then nobody can search it."] },
      { h: "Add a Windows share, NFS share or FTP server", list: ["Windows share (SMB): enter the server, the share and an account that can only read.", "NFS share: the person who runs the server mounts it below the documents folder first. Then enter that path.", "FTP: keep encryption (FTPS) on, unless the server doesn't support it."] },
      { h: "Manage a source", list: ["Scan now looks for changes at once.", "Test connection and Check permissions find out why a source can't be read.", "Check index compares the documents with the search index and repairs differences.", "Pause stops scanning. Documents already indexed stay searchable.", "Delete removes its documents from Findex, not from the original place."] },
      { h: "When you change the location", text: "A source that points to another place loses its sharing, so that nobody sees the new documents by accident. Data security has to share it again." },
    ],
  },
  {
    id: "models", title: "Models", path: "/admin/models", needs: "model.manage", intro: "Language models run on your own server. One finds matching text and comes with Findex. You upload the one that writes answers.",
    sections: [
      { h: "Upload a model", steps: ["Download an instruction-tuned model as a single GGUF file from a publisher you trust, and read its licence. On a server without a graphics card, 1 to 3 billion parameters in Q4 quality is a good start.", "Select Upload a model and choose the file. Findex shows how much this server has memory for.", "Enter a name and the licence, then select Upload. Keep the page open.", "If the upload breaks off, choose the same file again. It continues where it stopped.", "Findex checks the file and loads the model. It appears in the list when it's ready."] },
      { h: "Change a model", list: ["If it doesn't answer, use: another model that takes over.", "Creativity: keep it low for answers that stay close to the documents.", "Context: how much text the model reads at once. More needs more memory.", "Switch off hides a model without removing it."] },
    ],
  },
  {
    id: "people", title: "People", path: "/admin/users", needs: "user.manage", intro: "Accounts, their role, and the groups that decide which documents they can find.",
    sections: [
      { h: "Create an account", steps: ["Select New account and enter a username.", "Select Generate for a strong password, and give it to the person privately.", "Choose the role and groups, then select Create account."] },
      { h: "Roles", list: ["User: asks questions and reads documents shared with their groups.", "Power user: the same, plus search details and saved searches for tools that use the API.", "Administrator: also manages sources, models, accounts and settings.", "Data security: also decides who sees which documents, and reads the audit log. Nobody can be both administrator and data security."] },
      { h: "Why some changes wait", text: "Administrators can't open restricted documents by changing an account. Joining a restricted group, becoming a data security officer, and a new password for a member of a restricted group all wait until a data security officer approves them." },
    ],
  },
  {
    id: "search-index", title: "Search index", path: "/admin/index-versions", needs: "index_version.manage", intro: "The index makes documents searchable. You rarely need this page.",
    sections: [{ h: "Rebuild the index", steps: ["Select Build a new index. Searches keep using the current one.", "Wait until all documents are covered.", "Select Use this index. The previous one is kept for a while, so you can go back."] }],
  },
  {
    id: "settings", title: "Settings", path: "/admin/settings", needs: "settings.manage", intro: "The usual answer model, the text of the sign-in page and limits.",
    sections: [{ h: "Good to know", list: ["Everyone who can open the address can read the sign-in page, so put nothing secret there.", "If answers are cut off on a slow server, allow more time for one answer.", "Shorter sign-in times are safer on shared computers."] }],
  },
  {
    id: "access", title: "Access", path: "/security/acl", needs: "acl_policy.manage", intro: "Decides which groups can find and read which documents. Everything is private until you share it here.",
    sections: [
      { h: "Share a source", steps: ["Find the source in the list and select Change.", "Choose one or more groups, then select Save. People who lose access stop finding the documents at once. New access starts within moments, or a few minutes for a large source."] },
      { h: "Rules for folders", text: "Add a folder rule to treat one folder differently. The most specific rule counts: a rule for a document, then the deepest folder, then the source. A folder rule replaces the source's groups; it doesn't add to them." },
      { h: "Open and restricted groups", text: "Administrators can add people to an open group. For a restricted group they have to ask you. New groups are restricted." },
    ],
  },
  {
    id: "approvals", title: "Approvals", path: "/security/approvals", needs: "acl_policy.manage", intro: "Requests from administrators that would give somebody more access.",
    sections: [{ h: "Decide", list: ["Check with the person or their manager when a request surprises you.", "A new password for somebody in a restricted group would let the administrator sign in as that person. Approve it only when the person asked for it.", "Approve and Reject take effect at once and are written to the audit log."] }],
  },
  {
    id: "audit", title: "Audit log", path: "/security/audit", needs: "audit.read", intro: "Records sign-ins, opened documents, questions, changes and refused actions.",
    sections: [
      { h: "Search and export", list: ["Filter by kind, result and date. Times are in UTC.", "Export CSV saves up to 50,000 entries that match the filters."] },
      { h: "Text of questions", text: "The log notes that somebody asked something, not what. You can switch on the text on the Retention page. Tell people when you do." },
    ],
  },
  {
    id: "sensitive", title: "Sensitive text", path: "/security/sensitive", needs: "sensitive_pattern.manage", intro: "Protects parts of documents by what they say, using regular expressions.",
    sections: [{ h: "Two ways", list: ["Show only to one group: matching passages stay hidden from everyone else.", "Remove for everyone: matching text is replaced before Findex stores it.", "Try a pattern on a few documents first. Patterns only find what they describe, so use access rules for documents that are sensitive as a whole."] }],
  },
  {
    id: "exclusions", title: "Excluded files", path: "/security/exclusions", needs: "exclusion.manage", intro: "Files that must never be indexed, whatever source they are in.",
    sections: [{ h: "Write patterns", list: ["*.key matches every file that ends in .key.", "**/private/** matches everything in a folder named private.", "hr/disciplinary/** matches one folder in every source.", "Excluded files leave search as soon as you save."] }],
  },
  {
    id: "personal-data", title: "Personal data", path: "/security/dsr", needs: "dsr.process", intro: "For people who ask what Findex keeps about them, or want it erased.",
    sections: [{ h: "Handle a request", list: ["Export data saves a file with everything Findex keeps about the person.", "Erase data removes their conversations, feedback and saved searches. The account and the audit log stay.", "Backups still hold erased data until they are deleted."] }],
  },
  {
    id: "retention", title: "Retention", path: "/security/retention", needs: "retention.manage", intro: "How long conversations and audit entries are kept.",
    sections: [{ h: "Good to know", list: ["Conversations count from the last time they were used.", "The audit log is removed by whole months, once every entry in a month is old enough.", "Removal happens once a day."] }],
  },
];

export const moduleForPath = (path: string): Module | undefined => MANUAL.find((m) => m.path === path);

export function toMarkdown(): string {
  const parts = ["# Findex user manual", "This is the same text as the Help page in the app. Each person sees only the parts for their role there.",
    MANUAL.map((m) => `- [${m.title}](#${m.title.toLowerCase().replaceAll(" ", "-")})`).join("\n")];
  for (const m of MANUAL) {
    parts.push(`## ${m.title}`, m.intro);
    for (const s of m.sections) {
      parts.push(`### ${s.h}`);
      if (s.text) parts.push(s.text);
      if (s.steps) parts.push(s.steps.map((x, i) => `${i + 1}. ${x}`).join("\n"));
      if (s.list) parts.push(s.list.map((x) => `- ${x}`).join("\n"));
    }
  }
  return parts.join("\n\n").replace(/ (\*\*?[/.][^ ,]*|\*\.\w+|\S+\/\*\*) /g, " `$1` ") + "\n";
}
