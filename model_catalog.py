"""Normalize the authenticated app-server's model and reasoning catalog."""

def normalize_models(entries):
    models=[]
    seen=set()
    for entry in entries:
        if not isinstance(entry,dict) or entry.get("hidden"):
            continue
        model=entry.get("model") or entry.get("id")
        if not isinstance(model,str) or not model or model in seen:
            continue
        seen.add(model)
        efforts=[]
        seen_efforts=set()
        for e in entry.get("supportedReasoningEfforts") or []:
            if not isinstance(e,dict):continue
            effort=e.get("reasoningEffort")
            if isinstance(effort,str) and effort and effort not in seen_efforts:
                efforts.append({"id":effort,"description":str(e.get("description") or "")})
                seen_efforts.add(effort)
        default=entry.get("defaultReasoningEffort")
        if default not in seen_efforts:default=None
        models.append({"id":model,"label":str(entry.get("displayName") or model),
                       "default":bool(entry.get("isDefault")),
                       "default_effort":default,"efforts":efforts})
    return models

def preferred_model(models):
    return next((m["id"] for m in models if m["default"]),None)

def selected_options(model,effort):
    """Empty choices inherit the thread/server settings."""
    if not model:return {}
    result={"model":model["id"]}
    if effort in {x["id"] for x in model["efforts"]}:result["effort"]=effort
    return result
