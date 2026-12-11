# Story Intake and Rework Engine — implementation increment

Date: 2026-12-11

## Delivered in this increment

### Original intake
- Authenticated project-scoped endpoint: `POST /api/story-source/{project_id}/import`.
- Supported formats: TXT, Markdown, DOCX, EPUB and text-based PDF.
- Upload limit: 50 MiB; extracted text limit: 500,000 characters.
- DOCX/EPUB ZIP inspection rejects traversal, symlinks, encrypted entries, excessive entries, excessive uncompressed size and extreme compression ratios.
- EPUB extraction follows the OPF spine; scripts, styles, navigation and non-visible markup are excluded.
- PDF extraction uses pypdf; encrypted or image-only PDFs are rejected. OCR is not part of this increment.
- Original bytes are stored under private storage with a unique, non-overwriting path and SHA-256.
- Original file is registered as a private draft asset and can be retrieved through the authenticated asset file endpoint.
- An append-only, hash-chained intake ledger records project, asset, source hashes, declared origin, source platform, actor and extraction metadata.
- Previous imports remain in the project source history. The original source is locked and cannot be overwritten through the text editor.

### Provenance
The default origin is `baribudos_cross_conversation`: the owner declares that the work was developed by the user and ChatGPT in another conversation. This is recorded as a Baribudos-origin work, not third-party content. `baribudos_external_edition` covers an already exported Baribudos e-book. `third_party_source` requires a declared rights basis.

The ledger records the declaration and authenticated importing account. It does not claim cryptographic proof of an external chat transcript or independent identity verification.

### Rework
- The original source remains immutable.
- A new working edition is generated as a separate Story Revision Ledger revision.
- Supported modes: preserve/format, light revision, deep revision, canon adaptation and full editorial/visual rebuild.
- Preserve/format is available in deterministic prototype mode and keeps source wording while grouping paragraphs into pages.
- The other editorial rewrite modes require a configured provider. The service fails closed rather than pretending a template performed a deep rewrite.
- A source-to-working-edition unified diff is available at `GET /api/story-source/{project_id}/revision-diff?language=pt-PT`.
- Each generated revision is SHA-256 bound, versioned and marked pending review.
- Approval remains a separate owner/admin action in the append-only approval ledger. The original source's lock/validation is not final story approval.

## Operational limits and next work

- Configure a real story provider in the server environment before enabling editorial rewrite modes. No provider key is committed or configured by this change.
- PDF extraction is text-only; scanned/image PDFs require a later OCR workflow.
- The first diff is text-based, not yet a full chapter/scene semantic diff.
- The five-story volume guide remains blocked until a bundle builder can select five distinct, same-IP/saga/language revisions with valid approval and required media evidence.
- This increment does not publish, list products, capture payments, upload to Amazon, activate ads or deploy to production.
