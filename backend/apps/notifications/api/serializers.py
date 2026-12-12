def notification_out(n) -> dict:
    return {"id": str(n.pk), "kind": n.kind, "severity": n.severity, "params": n.params,
            "object_type": n.object_type, "object_id": n.object_id,
            "created_at": n.created_at.isoformat(), "read_at": n.read_at.isoformat() if n.read_at else None}
