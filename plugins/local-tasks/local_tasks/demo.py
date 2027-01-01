"""A disposable project, built exclusively via the same operations as real agents."""
from .catalog import Catalog


def example(root):
    catalog = Catalog(root)
    catalog.create("WEB", "Order checkout", actor="planner")
    db = catalog.open("WEB", "planner")

    def add(title, body, *parents, priority="normal"):
        return db.create_task("WEB", title, description=body, priority=priority,
                              depends_on=list(parents))["key"]

    schema = add("Define the order contract", "Specify the product, quantity, and shipping address fields.")
    tariffs = add("Set shipping rates", "Agree on the minimum order value for free shipping in RUB.")
    api = add("Implement order creation", "Validate the order and return the total including shipping.",
              schema, tariffs, priority="high")
    ui = add("Build the checkout form", "Match the order contract and show errors next to the affected fields.",
             schema, priority="high")
    smoke = add("Test checkout", "Go from cart to confirmation with every shipping option.",
                api, ui, priority="urgent")
    limits = add("Test the free shipping threshold", "Check totals just below, at, and above the threshold.",
                 tariffs, priority="high")
    docs = add("Update API examples", "Include a sample request and response.", schema)
    add("Prepare the release", "Attach the final checks and changelog.", smoke, limits, docs)
    add("Review error messages", "Remove internal error codes from customer messages.", priority="low")

    db.claim_task(key=schema, actor="analyst")
    db.publish_artifact(schema, 2, "order.json", text='{"sku":"paper","qty":2}\n',
                        media_type="application/json", actor="analyst")
    db.publish_artifact(schema, 2, "order.json", expected_revision=1, actor="analyst",
                        text='{\n  "sku": "paper",\n  "qty": 2,\n  "address": "18 Maple Street"\n}\n',
                        media_type="application/json")
    db.report_task(schema, 2, "Orders require sku, qty, and address.", "The example passed schema validation.",
                   actor="analyst")

    db.claim_task(key=tariffs, actor="api-dev")
    db.publish_artifact(tariffs, 2, "tariffs.json", text='{"minimum":3000,"fee":250,"currency":"RUB"}\n',
                        media_type="application/json", actor="api-dev")
    db.report_task(tariffs, 2, "Shipping costs 250 RUB for orders below 3,000 RUB. Otherwise it is free.",
                   "Checked subtotals of 2,999 and 3,000 RUB.", actor="api-dev")

    db.claim_task(key=api, actor="api-dev")
    db.publish_artifact(api, 2, "response.json", media_type="application/json", actor="api-dev",
                        text='{\n  "id": "ord_104",\n  "subtotal": 2750,\n  "delivery": 250,\n  "total": 3000\n}\n')
    db.publish_artifact(api, 2, "checks.txt", text="OK  POST /orders\nOK  Invalid qty\nOK  Empty address\n",
                        actor="api-dev")
    db.report_task(api, 2, "POST /orders accepts an order and returns the total.",
                   "All three handler tests passed.", actor="api-dev", outcome="review",
                   next_step="Check the shipping fee and the error for an empty address.", to_agent="qa-runner")

    db.claim_task(key=ui, actor="ui-dev")
    db.add_comment(ui, "Checking how long addresses wrap on mobile.", actor="ui-dev")
    db.claim_task(key=limits, actor="test-gen")
    db.publish_artifact(limits, 2, "cases.csv", media_type="text/csv", actor="test-gen",
                        text="subtotal,delivery\n2999,250\n3000,0\n3001,0\n")
    db.report_task(limits, 2, "Prepared three cases around the 3,000 RUB threshold.",
                   "Verified the expected fees against tariffs.json.", actor="test-gen",
                   outcome="handoff", next_step="Compare the API responses with cases.csv.", to_agent="qa-runner")
    return db
