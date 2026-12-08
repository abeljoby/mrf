# Material Request Form portal — implementation draft

Status: proposal for discussion, 30 November 2026. No backend has been implemented or deployed. Based on the supplied MRF workflow diagram. Hosting capabilities and business rules below require confirmation.

## 1. Architecture and exact proposed stack

Keep the Astro marketing website static and deploy a separate internal portal at `mrf.<approved-domain>`. The domain is a placeholder, not a configured destination. Use a separate repository, deployment and database for the portal. Link to it from the marketing site when ready.

| Layer | Proposed choice |
| --- | --- |
| Backend | Laravel 13.x, PHP 8.4 with current security patches |
| UI | Server-rendered Laravel Blade, Tailwind CSS 4, Alpine.js 3 for small interactions |
| Database | MySQL 8.4 LTS, InnoDB, utf8mb4 |
| Authentication | Laravel session authentication and password reset; admin-created accounts, no public registration; TOTP MFA for privileged users |
| Authorization | Laravel policies and company/project memberships, with explicit role assignments |
| Jobs | Laravel database queue; database cache for scheduler locks; cron-driven short workers |
| Notifications | In-app records plus queued email through authenticated SMTP; no approvals by email link alone |
| Documents | Authenticated printable Blade views for MRF, PR, PO and delivery note; browser Save as PDF for MVP |
| Files | Private filesystem outside the web document root, downloaded through authorization checks |
| Asset build | Vite, npm and Node 22 LTS in development/CI only; Composer 2 for PHP dependencies |
| Hosting | cPanel Apache/PHP-FPM, HTTPS subdomain, MySQL, PHP CLI and cron |

Pin exact package versions in Composer/npm lockfiles when scaffolding. Laravel 13 requires PHP >=8.3; PHP 8.4 is the proposed deployment target. Verify MySQL 8.4 availability with the provider; cPanel by itself does not guarantee this stack. If the provider cannot meet the prerequisites, host this same portal on a managed PHP server and point the portal subdomain there. No change to the public Astro deployment is required.

## 2. Workflow

1. **Supervisor:** record or select the complaint/job number; create an MRF with site, company, required date and item quantities; save draft or submit.
2. **Engineer:** review the assigned project's request; approve, return for correction or reject with a reason.
3. **Manager:** review the engineer-approved revision; approve, return or reject. An edited and resubmitted request starts both approvals again.
4. **System/stockist:** after manager approval, check available quantities in the selected warehouse and reserve stock atomically. Available stock is on-hand minus active reservations. The stockist confirms actual issue; the automated check does not physically release goods.
5. **Available quantity:** stockist issues against the reservation, decreasing on-hand and reserved quantities together; prepare delivery note and schedule delivery.
6. **Shortfall:** automatically create one linked draft purchase requisition for missing quantities. The purchase executive selects suppliers, prices and dates, then creates a draft PO. PO authorization and supplier dispatch are explicit actions, subject to the client's purchasing authority rules.
7. **Goods receipt:** stockist records actual accepted receipts against PO lines. Receiving adds inventory once; outstanding MRF quantities can then be reserved and issued. Support partial receipts and outstanding balances.
8. **Delivery:** record scheduled and actual delivery, recipient acknowledgement and accepted quantities per line. Delivery notes are immutable once issued; corrections use a recorded reversal/replacement.
9. **Close:** allow closure only when every non-cancelled approved quantity has been delivered and acknowledged. Authorized cancellation of a remaining balance requires a reason and releases reservations. Keep all approval and stock history.

### Partial stock example

An MRF needs 10 filters; 6 are available. Reserve 6, create a PR for 4, and allow delivery of the first 6. Receive, issue and deliver the remaining 4 later. The MRF stays open until all 10 are acknowledged. Stock, procurement and delivery progress are tracked per line; a single available/unavailable flag is insufficient.

### States

Approval: `draft → pending_engineer → pending_manager → approved`. Side states: `returned`, `rejected`, `cancelled`. A returned request has an editable revision and must be resubmitted.

Fulfilment (after approval): `open → in_progress → fulfilled → closed`, with separate line quantities for reserved, awaiting purchase, issued and delivered. Display badges such as “Partially delivered” and “Awaiting purchase” from those quantities. Do not force purchasing and stock release into mutually exclusive request states.

## 3. Roles and screens

| Role | Main screens and permitted actions |
| --- | --- |
| Supervisor | My requests, complaint/job reference, MRF editor, status/history, delivery acknowledgement |
| Engineer | Assigned approval inbox, MRF detail, approve/return/reject |
| Manager | Assigned approval inbox, approve/return/reject, authorized cancellation |
| Stockist | Warehouse availability, reservations, stock issues, goods receipts, delivery notes and delivery confirmation |
| Purchase executive | Shortfall inbox, PR/PO drafts, suppliers, expected receipt dates |
| Administrator | Users, scoped roles, projects, warehouses, catalogues and approval assignments; no implicit right to bypass approvals |

Use one MRF detail screen with items, approval history, stock/procurement progress and documents. Show actions according to both current state and server-enforced permissions. Company and project access must be scoped in every query and download.

## 4. Minimum data model

- **Organization:** companies, projects/sites, users, memberships, scoped roles and named approver assignments.
- **Requests:** complaints/job references, MRFs, versioned MRF lines, attachments, approvals (actor, decision, revision, comment, timestamp).
- **Inventory:** items/SKUs, units of measure, warehouses, balances, reservations and append-only stock movements (receipt, issue, return, adjustment/reversal).
- **Purchasing:** suppliers, PRs and lines, POs and lines, receipt headers and lines; explicit allocation links between purchase lines and MRF lines.
- **Delivery:** deliveries/notes, delivery lines linked to issued MRF quantities, recipient acknowledgements and exception reasons.
- **Operations:** audit events, queued jobs, failed jobs, notification records and durable outbound events.

Use decimal quantities and money, never floating-point numbers. Assign unique human-readable document numbers plus internal IDs. Store UTC timestamps and display Asia/Dubai time. Copy the approved item description/unit into the request revision so catalogue edits cannot rewrite approved documents.

## 5. Transaction rules

- Approval, reservation, issue, receipt and delivery updates execute as database transactions with authorization and state checks.
- Lock affected inventory rows in a consistent order during reservation/issue; prohibit negative available or on-hand quantities. Concurrent requests cannot claim the same last unit.
- Enforce unique approval/document/event keys so double clicks and retry jobs cannot duplicate approvals, PRs, receipts or stock movements.
- Commit workflow changes and a durable outbound event together. Send email/process automated purchasing work after commit, with retries; notification failure must not lose or reverse an approval.
- Requested quantities cannot change after approval without a new revision and approval cycle. Reject/return is not deletion. Changes after stock issue use explicit cancellation/return rules.
- Reserve stock until issue or authorized cancellation; any automatic reservation expiry requires a separately agreed business rule.

## 6. cPanel deployment runbook

### Provider prerequisites — verify before implementation commitment

PHP 8.4 for web **and CLI**, Laravel-required extensions including PDO MySQL, Composer 2 or uploadable production dependencies, MySQL 8.4, HTTPS, Apache rewrite support, writable private storage, one-minute cron, permission to run short CLI queue workers, outbound SMTP, backups and SSH/deployment access. Confirm resource/process limits. These capabilities have not been checked on the client's hosting account.

### Paths and isolation

Example application path: `/home/<account>/apps/kkp-mrf`. Configure the portal subdomain's document root to `/home/<account>/apps/kkp-mrf/public`. Only Laravel's `public` directory may be web-accessible; do not put `.env`, `vendor`, the database or private uploads in `public_html`. If the host restricts document roots, ask the provider to configure a supported public-only layout.

Use separate `mrf-staging.<domain>` and production subdomains, databases, storage and mail settings. Staging mail goes to a test recipient; never reuse production personal data by default.

### Build and release

1. In CI: install locked dependencies, run workflow/inventory tests against MySQL, build Vite assets and produce a release artifact including production PHP dependencies and `public/build`. Build against the target PHP/extensions; validate platform requirements on the server.
2. Back up the database and files before schema changes. Upload/unpack the artifact using an SSH deploy key scoped to the application. Keep `.env` and uploads persistent outside replaceable release files.
3. Set `APP_ENV=production`, `APP_DEBUG=false`, the HTTPS `APP_URL`, database credentials, session cookie settings, database queue/cache drivers and SMTP details. Generate `APP_KEY` once and retain it securely across releases.
4. Allow the PHP process to write `storage` and `bootstrap/cache`; use least-privilege ownership, not blanket world-writable permissions.
5. Run `php artisan migrate --force` and `php artisan optimize` using the provider's PHP 8.4 binary. Prefer backward-compatible migrations; use a brief maintenance window where needed.
6. Enable cron and check login, approvals, uploads, queue delivery and a sample document. Confirm that private URLs are inaccessible without authorization. Keep a previous release and a documented database restore procedure; code rollback alone does not undo migrations.

### Scheduler and queue

Add one cPanel cron job each minute, replacing placeholders and confirming the PHP CLI path:

```cron
* * * * * cd /home/<account>/apps/kkp-mrf && /path/to/php84 artisan schedule:run >> /home/<account>/logs/mrf-scheduler.log 2>&1
```

Configure the Laravel scheduler to invoke `queue:work database --stop-when-empty --max-time=45 --timeout=30 --tries=3` every minute with `withoutOverlapping()`. Set the database connection's `retry_after` above the worker timeout (for example, 90 seconds). Use persistent database-backed scheduler locks. This suits small notification/document workloads; jobs must finish within host limits. Emails may take approximately a minute plus queue backlog; approval and stock transactions remain synchronous. Monitor failures, backlog and scheduler heartbeat, and rotate logs.

If short workers or minute-level cron are unavailable, move the portal to managed PHP hosting with a supervised queue worker. Do not rely on a browser remaining open to advance the workflow.

### Operations

HTTPS-only secure sessions, CSRF protection, login throttling, scoped downloads, restricted upload types/sizes and audit history are part of the MVP. Back up the database and private files daily to a separate destination; agree retention and acceptable data loss/downtime with the client and test restoration before launch. Keep application secrets out of Git and logs. Confirm data location and access requirements with the client before choosing a host.

## 7. Delivery sequence and acceptance

1. Confirm workflow rules and hosting prerequisites; establish users, projects, approvers, items and opening stock.
2. Implement login, scoped roles, MRF drafts/submission, two approvals, corrections and audit history.
3. Implement reservations, issues, partial-stock handling and linked PR/PO drafts.
4. Implement receipts, delivery scheduling/notes, recipient acknowledgement and guarded closure.
5. Add notifications, print views, CSV exports, backups, monitoring, staging UAT and production deployment.

Acceptance scenarios: normal stock fulfilment; no-stock purchase path; mixed/partial stock; partial receipt/delivery; return and resubmission; rejection/cancellation; concurrent reservations; duplicate submissions/receipt retries; prohibited cross-project access; failed email and recovery; cancelled purchase allocation; stock return; closure with outstanding quantities; backup restore. Use integration tests against MySQL for locking and transaction behavior.

## 8. Decisions still needed

1. Is the complaint number entered from an existing system or generated here? Is there one MRF per complaint, or many?
2. Who is the named engineer and manager for each project? Can approvers also submit? Who acts during absence?
3. Who authorizes and sends a PO, and are there value thresholds or quotation requirements? The diagram's automatic PR/PO step is interpreted here as a draft, not automatic supplier commitment.
4. Is inventory already tracked somewhere? Which warehouses, units, opening balances and stock adjustment rules apply?
5. Are partial deliveries allowed, and who confirms receipt at the destination? Are returns, over-receipts and item substitutions permitted?
6. How many users/requests, what attachments, and what notification channels and data-location requirements are expected?

## References

- [Laravel 13 deployment and PHP requirements](https://laravel.com/framework/docs/deployment)
- [Laravel queues](https://laravel.com/framework/docs/13.x/queues)
- [Laravel scheduler](https://laravel.com/framework/docs/13.x/scheduling)
- [cPanel domain configuration](https://docs.cpanel.net/cpanel/domains/domains/)
- [cPanel cron jobs](https://docs.cpanel.net/cpanel/advanced/cron-jobs/)
