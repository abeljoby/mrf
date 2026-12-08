# MRF workflow demo

Run from the workspace with Python 3.10 or newer. No packages are needed.

```sh
python3 demo/app.py
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000) in a browser on the same machine. Material Requests opens in the Engineer role. Use the profile icon at the top right to switch demo roles. Select **MRF-0001** for the sample walkthrough, or use **New request** to start with a complaint number of your own.

The **Dashboard** links to the approval inbox, inventory register, purchasing, stock release and deliveries. On a fresh database, the request list includes four sample requests across three departments. Open a PR, PO or delivery note from its register to inspect or print it. Supervisors can edit a submitted request until the engineer approves it.

## Walkthrough

1. As **Engineer**, approve MRF-0001 for complaint CMP-1042 at Marina Tower. Switch to **Manager** and approve again.
2. Inspect the split. The request needs 10 air filters, two LED drivers and one pressure valve. Stock covers six filters and both drivers. Four filters and the valve appear on draft PR-0001.
3. Switch to **Stockist**. Release the available quantities and set a delivery date. Open DN-0001 to view or print it. Switch to **Supervisor** and acknowledge the delivery. The request remains open.
4. Switch to **Purchase executive** and record a sample supplier to create PO-0001. As **Stockist**, record receipt of the shortage. You can enter fewer units to show partial receipt.
5. Release the received quantities on a new delivery note. As **Supervisor**, acknowledge delivery. Once every requested quantity is acknowledged, the MRF closes automatically.
6. Open **Inventory** for on-hand, reserved and available balances. The MRF activity log records approvals and fulfilment.

The default SQLite database lives at `demo/data/mrf-demo.sqlite3` and retains workflow and stock between runs. Start a fresh walkthrough with a new file:

```sh
python3 demo/app.py --db /tmp/mrf-walkthrough-2.sqlite3
```

Use `--port 8001` if the default port is occupied. The demo uses one sample warehouse and whole-unit quantities. Roles are simulated. POs stay inside the demo, and inventory starts from sample data. The stock register import and production access rules can be decided after the walkthrough.

## Project layout

- [Demo application](demo/app.py) contains the server, workflow rules, and page rendering.
- [Stylesheet](demo/static/style.css) and [material picker](demo/static/materials.js) are the browser assets.
- `demo/data/` contains local SQLite data and is ignored by Git.
- [Handoff brief](docs/handoff-brief.txt) and [implementation brief](docs/mrf-implementation-brief.md) contain the background and proposed production design.
- [Workflow diagram](docs/images/mrf-flow.png) and [meeting notes](docs/images/notes-1.png) are the original visual references.
