"""Detect and install the TokenWise VSIX into local VS Code compatible IDEs."""
import asyncio
import shutil
import subprocess

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from .config import ROOT

router = APIRouter(prefix="/api/ides")

KNOWN = {
    "code": "Visual Studio Code",
    "code-insiders": "Visual Studio Code Insiders",
    "code-oss": "Code OSS",
    "codium": "VSCodium",
    "cursor": "Cursor",
    "windsurf": "Windsurf",
    "positron": "Positron",
    "antigravity-ide": "Antigravity",
}
VSIX = ROOT.parent / "extension" / "tokenwise.vsix"


def installed():
    result = []
    for command, name in KNOWN.items():
        executable = shutil.which(command)
        if executable and not any(item["path"] == executable for item in result):
            result.append({"id": command, "name": name, "path": executable})
    return result


@router.get("")
def list_ides():
    return {"ides": [{"id": x["id"], "name": x["name"]} for x in installed()],
            "extensionReady": VSIX.is_file()}


class InstallRequest(BaseModel):
    id: str


@router.post("/install")
async def install(body: InstallRequest):
    ide = next((x for x in installed() if x["id"] == body.id), None)
    if not ide:
        raise HTTPException(404, "That supported IDE is not installed on this computer.")
    if not VSIX.is_file():
        raise HTTPException(503, "Build the TokenWise editor extension first.")
    try:
        result = await asyncio.to_thread(
            subprocess.run,
            [ide["path"], "--install-extension", str(VSIX), "--force"],
            capture_output=True, text=True, timeout=90, check=False,
        )
    except subprocess.TimeoutExpired:
        raise HTTPException(504, f"{ide['name']} did not finish installing in time.") from None
    if result.returncode:
        detail = (result.stderr or result.stdout or "Installer failed.").strip()[-700:]
        raise HTTPException(502, f"{ide['name']} could not install TokenWise. {detail}")
    return {"message": f"TokenWise installed in {ide['name']}. Reload that IDE to start using it."}
