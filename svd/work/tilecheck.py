import json,sys
d=json.load(open(sys.argv[1]))
ok=bad=none=0; badl=[]; nonel=[]
for a,r in d.items():
    if not r["fields"]: none+=1; nonel.append(r["name"]); continue
    cov=[0]*32
    for f in r["fields"]+[{"lsb":x[0],"width":x[1]} for x in r["reserved"]]:
        for b in range(f["lsb"],min(32,f["lsb"]+f["width"])): cov[b]+=1
    if all(c==1 for c in cov): ok+=1
    else: bad+=1; badl.append(r["name"]+":"+"".join(str(min(c,9)) for c in reversed(cov)))
print("tile ok",ok,"bad",bad,"nofields",none)
print("\n".join(badl)); print("NOFIELDS", " ".join(nonel))
