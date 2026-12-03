from flask import jsonify, request


def ok(data=None, message=None, status=200, **extra):
    payload = {"success": True}
    if message:
        payload["message"] = message
    if data is not None:
        payload["data"] = data
    payload.update(extra)
    return jsonify(payload), status


def paginate(query, serializer=lambda o: o.to_dict()):
    page = max(request.args.get("page", 1, type=int), 1)
    per_page = min(max(request.args.get("per_page", 20, type=int), 1), 200)
    pagination = query.paginate(page=page, per_page=per_page, error_out=False)
    return ok(
        [serializer(item) for item in pagination.items],
        pagination={
            "page": pagination.page,
            "per_page": pagination.per_page,
            "total": pagination.total,
            "pages": pagination.pages,
        },
    )
