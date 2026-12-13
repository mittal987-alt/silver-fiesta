def route_document(document_type):

    if document_type == "Invoice":
        return "Finance Department"

    elif document_type == "Resume":
        return "Recruitment Department"

    elif document_type == "Application Form":
        return "Application Processing Department"

    else:
        return "Manual Review"