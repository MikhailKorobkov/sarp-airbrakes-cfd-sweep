# Python Script, API Version = V261
import traceback
log_path = r"C:\airbrakes_CFD\cli_debug.log"
with open(log_path, "w") as lf:
    lf.write("STARTED\n")
    try:
        root = GetRootPart()
        bodies = [b.GetName() for b in root.GetAllBodies()]
        lf.write("ROOT=%s | BODIES=%s\n" % (root.GetName(), str(bodies)))
        with open(r"C:\airbrakes_CFD\prep_rocket_single.py", "r") as sf:
            code = sf.read()
        exec(compile(code, r"C:\airbrakes_CFD\prep_rocket_single.py", "exec"), globals())
        lf.write("FINISHED OK\n")
    except Exception:
        lf.write(traceback.format_exc())
        raise
