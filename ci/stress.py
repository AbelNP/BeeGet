import gc
def pytest_runtest_logfinish(nodeid, location):
    print("\n<gc after", nodeid.encode("ascii", "replace").decode(), end=">", flush=True)
    gc.collect()
