# MRF workflow demo

Run from the workspace with Python 3.10 or newer. No packages are needed.

```sh
python3 demo/app.py
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000) in a browser on the same machine. The Supervisor dashboard opens by default. Use the profile icon at the top right to switch demo roles. Use **New Request** to start with a complaint number of your own.

The **Dashboard** links to the approval inbox, inventory register, purchasing, stock release and deliveries. On a fresh database, the request list includes four sample requests across three departments. Open a PR, PO or delivery note from its register to inspect or print it. Supervisors can edit a submitted request until the engineer approves it.

## Walkthrough

Choose **Start as Supervisor** on your first visit for a guided request, or **Explore on my own** for one-time page tips. Use **Support → Restart walkthrough** to return to the Supervisor dashboard and begin the tour again. The tour uses the wording in [walkthrough-copy.md](demo/data/walkthrough-copy.md).

1. On the **Supervisor dashboard**, select **New Request**. Review the prefilled request for complaint CMP-1042 at Marina Tower and select **Submit Request**. Switch to **Engineer** and approve the new MRF. Switch to **Manager** and approve again.
2. Inspect the split. The request needs 10 air filters, two LED drivers and one pressure valve. On a fresh database, stock covers six filters and both drivers. Four filters and the valve appear on the draft requisition.
3. Switch to **Stockist**. Release the available quantities and set a delivery date. Open the delivery note to view or print it. Switch to **Supervisor** and acknowledge the delivery. The request remains open.
4. Switch to **Purchase executive** and record a sample supplier to create a purchase order. As **Stockist**, record receipt of the shortage. You can enter fewer units to show partial receipt.
5. Release the received quantities on a new delivery note. As **Supervisor**, acknowledge delivery. Once every requested quantity is acknowledged, the MRF closes automatically.
6. Open **Inventory** for on-hand, reserved and available balances. The MRF activity log records approvals and fulfilment.

The default SQLite database lives at `demo/data/mrf-demo.sqlite3` and retains workflow and stock between runs. Start a fresh walkthrough with a new file:

```sh
python3 demo/app.py --db /tmp/mrf-walkthrough-2.sqlite3
```

Use `--port 8001` if the default port is occupied. The demo uses one sample warehouse and whole-unit quantities. Roles are simulated. POs stay inside the demo, and inventory starts from sample data. The stock register import and production access rules can be decided after the walkthrough.

## GitHub Pages demo

The Pages build runs the same Python workflow and SQLite database inside the visitor’s browser using Pyodide. Each browser profile starts with sample requests. Progress survives refreshes and role switches in that profile. Clearing the site’s browser data starts a new walkthrough. The first visit downloads the browser runtime with the app assets.

To publish from this repository:

1. In **Settings → Pages → Build and deployment**, select **GitHub Actions** as the source.
2. Push the demo or its workflow to `dev`. The **Deploy MRF demo to Pages** workflow builds and deploys that branch. In **Settings → Environments → github-pages**, allow deployments from `dev`.
3. Open the URL reported by the successful deployment. With the default project domain, the address is `https://abeljoby.github.io/mrf/`.

The KKP website uses a separate project site at `https://abeljoby.github.io/kkp/`. Each repository has its own Pages settings, deployment workflow and URL.

For a future custom domain, set `mrf.kkpgroup.ae` in the MRF repository’s **Settings → Pages → Custom domain**, then create a DNS `CNAME` named `mrf` pointing to `abeljoby.github.io`. Enable **Enforce HTTPS** when the certificate is ready. Configure the main website’s domain separately in the KKP repository. A new hostname starts a fresh browser-local MRF demo. [GitHub custom domain instructions](https://docs.github.com/en/pages/configuring-a-custom-domain-for-your-github-pages-site/managing-a-custom-domain-for-your-github-pages-site)

To preview the same artifact locally, run:

```sh
python3 demo/pages/build.py
python3 -m http.server 8001 --bind 127.0.0.1 --directory demo/dist
```

Open [the static preview](http://127.0.0.1:8001/). The build downloads checksum-pinned runtime files into the ignored `demo/dist/` folder. The deployment contains application code and sample seed data. The server demo’s SQLite file stays in `demo/data/`. Routes use URL fragments so deep links and refreshes work under the repository path.

## Project layout

- [Demo application](demo/app.py) contains the server, workflow rules, and page rendering.
- [Stylesheet](demo/static/style.css) and [material picker](demo/static/materials.js) are the browser assets.
- `demo/data/` contains local SQLite data and is ignored by Git.
- [Handoff brief](docs/handoff-brief.txt) and [implementation brief](docs/mrf-implementation-brief.md) contain the background and proposed production design.
- [Workflow diagram](docs/images/mrf-flow.png) and [meeting notes](docs/images/notes-1.png) are the original visual references.
