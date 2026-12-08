import json
import os
from datetime import datetime

QUEUE_FILE = os.path.join(
    os.path.dirname(__file__),
    "review_queue.json"
)


def add_to_review_queue(filename, document_type):

    if os.path.exists(QUEUE_FILE):
        with open(QUEUE_FILE, "r") as file:
            queue = json.load(file)
    else:
        queue = []

    review_item = {
        "filename": filename,
        "document_type": document_type,
        "reason": "Document classification requires verification",
        "status": "Pending",
        "uploaded_at": datetime.now().isoformat()
    }

    queue.append(review_item)

    with open(QUEUE_FILE, "w") as file:
        json.dump(queue, file, indent=4)

    return review_item


def get_review_queue():

    if not os.path.exists(QUEUE_FILE):
        return []

    with open(QUEUE_FILE, "r") as file:
        return json.load(file)
