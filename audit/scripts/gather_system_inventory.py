import os
import sys
import json
import subprocess
import shutil

inventory = {}

# 1. Workspace
inventory["active_directory"] = os.getcwd()
inventory["python_version"] = sys.version
inventory["platform"] = sys.platform

# 2. Dependencies
tools = ["ffmpeg", "ffprobe", "node", "npm", "git", "python"]
tool_versions = {}
for t in tools:
    p = shutil.which(t)
    ver = "not found"
    if p:
        try:
            res = subprocess.run([t, "--version"], capture_output=True, text=True, timeout=5)
            ver = res.stdout.splitlines()[0] if res.stdout else res.stderr.splitlines()[0] if res.stderr else "available"
        except Exception as e:
            ver = str(e)
    tool_versions[t] = {"path": p, "version": ver}
inventory["tools"] = tool_versions

# Check Remotion and MoviePy specifically
inventory["remotion"] = {"installed": False, "details": "No package.json or remotion command in workspace root"}
if os.path.exists("package.json"):
    try:
        with open("package.json", "r") as pf:
            pj = json.load(pf)
            deps = {**pj.get("dependencies", {}), **pj.get("devDependencies", {})}
            rem_deps = {k: v for k, v in deps.items() if "remotion" in k}
            inventory["remotion"] = {"installed": len(rem_deps) > 0, "dependencies": rem_deps}
    except Exception as e:
        inventory["remotion"] = {"installed": False, "error": str(e)}

# 3. Environment Variables (NAMES ONLY)
env_names = sorted(list(os.environ.keys()))
inventory["environment_variables"] = env_names

# 4. Git history
try:
    log_res = subprocess.run(
        ["git", "log", "-n", "10", "--pretty=format:%h|%an|%ad|%s", "--date=iso"],
        capture_output=True, text=True
    )
    commits = []
    for line in log_res.stdout.splitlines():
        if "|" in line:
            parts = line.split("|")
            commits.append({"hash": parts[0], "author": parts[1], "date": parts[2], "subject": parts[3]})
    inventory["git_commits"] = commits
    
    status_res = subprocess.run(["git", "status", "-s"], capture_output=True, text=True)
    inventory["git_status"] = status_res.stdout.splitlines()
except Exception as e:
    inventory["git_error"] = str(e)

# 5. Installed skills in user/system directories
skills_roots = [
    r"C:\Users\Admin\.gemini\config\plugins",
    r"C:\Users\Admin\.gemini\antigravity\builtin\skills",
    r"C:\Users\Admin\.gemini\config\skills"
]
discovered_skills = []
for sr in skills_roots:
    if os.path.exists(sr):
        for root, dirs, files in os.walk(sr):
            if "SKILL.md" in files:
                skill_path = os.path.join(root, "SKILL.md")
                # Read title/desc from frontmatter
                name = os.path.basename(root)
                desc = ""
                try:
                    with open(skill_path, "r", encoding="utf-8") as sf:
                        content = sf.read(1024)
                        for line in content.splitlines():
                            if line.startswith("name:"):
                                name = line.replace("name:", "").strip()
                            if line.startswith("description:"):
                                desc = line.replace("description:", "").strip()
                except Exception:
                    pass
                discovered_skills.append({
                    "name": name,
                    "path": skill_path,
                    "description": desc
                })

inventory["discovered_skills"] = discovered_skills

with open("audit/system_inventory.json", "w", encoding="utf-8") as f:
    json.dump(inventory, f, indent=2)

print(f"Gathered system inventory successfully! Skills found: {len(discovered_skills)}")
