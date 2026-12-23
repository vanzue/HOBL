# Copyright (c) Microsoft. Licensed under the MIT license.
"""S14 byte replay. Each cell is one fresh JVM. Never time the attach gate."""
import hashlib
import csv
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import time
import petclinic_counters as pmc

SRC=Path(__file__).resolve().parent
BASE=Path('/Users/Shared/hobl_bin')
DATA=Path('/Users/Shared/hobl_data')
OUT=DATA/'h1'
BIN=SRC/'jdk/Contents/Home/bin'
REPO=BASE/'m2-spring-petclinic'
AGENT=REPO/'org/jacoco/org.jacoco.agent/0.8.16/org.jacoco.agent-0.8.16-runtime.jar'
CLASSES=OUT/'classes'
CP=f'{CLASSES}:{AGENT}'


def require(ok,message):
    if not ok:
        raise RuntimeError(' ERROR - '+message)


def run(args,log,**kwargs):
    with log.open('x') as stream:
        subprocess.run(args,stdout=stream,stderr=subprocess.STDOUT,check=True,timeout=1500,**kwargs)


def power(label):
    value=subprocess.check_output(['/usr/bin/pmset','-g','batt'],text=True,timeout=15)
    require("drawing from 'AC Power'" in value and 'discharging' not in value.lower(),'AC required')
    with (OUT/'power.tsv').open('a') as stream:
        stream.write(f'{time.time_ns()}\t{label}\tOnline\n')


def capture(d,cmd,recorder,env):
    with tempfile.TemporaryDirectory(prefix='h1-') as tmp:
        gate=Path(tmp); trace=gate/'session.trace'
        work=dict(os.environ,HOBL_PETCLINIC_GATE=str(gate))
        try:
            with (d/'xctrace.log').open('x') as log, (d/'java.log').open('x') as child:
                info=pmc.capture(recorder,env,gate,trace,'replay',cmd,work,log,child)
            (d/'capture.json').write_text(json.dumps(info,indent=2))
        finally:
            if trace.is_dir():
                subprocess.run(['/usr/bin/ditto','-c','-k','--keepParent',trace,d/'replay.trace.zip'],check=True,timeout=600)
        pmc.verify(recorder,env,trace,d/'replay.toc.xml',info)


def cell(label,arm,recording=None):
    d=OUT/label/arm;d.mkdir(parents=True)
    power(f'{label}/{arm}/start')
    cmd=[BIN/'java']
    if recording:
        cmd.extend(['--enable-native-access=ALL-UNNAMED',f'-javaagent:{OUT}/gate.jar=replay',
                    f'-XX:StartFlightRecording=settings={SRC}/concurrency.jfc,filename={d}/replay.jfr,dumponexit=true,paired=true',
                    '-Xlog:jfr+startup=off',f'-Xlog:gc+init,gc+task,safepoint:file={d}/gc.log:utc,uptimenanos,pid,tid,level,tags:filecount=0'])
    cmd.extend(['-cp',CP,'H1Replay','run',OUT,d,arm,str(bool(recording)).lower()])
    if recording:
        capture(d,cmd,*recording)
        require((d/'replay.jfr').stat().st_size and (d/'gc.log').stat().st_size,'Missing H1 Java evidence')
    else:
        run(cmd,d/'java.log')
    power(f'{label}/{arm}/end')
    with (d/'batch.tsv').open() as f:
        r,=csv.DictReader(f,delimiter='\t')
    require(r['arm']==arm and r['runtime']=='25.0.5.1+2-LTS' and r['vendor']=='Microsoft' and r['arch']=='aarch64','Unexpected H1 JVM')
    print('H1',label,arm,'ns='+r['wall_ns'],flush=True)
    return int(r['wall_ns'])


def main(mode):
    prefix=mode in ('stateq','states')
    stage={'stateq':'qualify','states':'score'}.get(mode,mode)
    orders=('BDPT','BDTP','DPTB','PTBD','TBPD') if prefix else ('ABCD','ABDC','BCAD','CDBA','DACB')
    arms=['B','D','P','T','Dp','Tp'] if prefix else ['A','B','C','D','Dp']
    require(stage in ('qualify','score') and platform.machine()=='arm64' and sys.platform=='darwin','Expected Mac ARM64 H1')
    require(not any(os.environ.get(k) for k in ('JAVA_TOOL_OPTIONS','_JAVA_OPTIONS','JDK_JAVA_OPTIONS','MAVEN_OPTS','MAVEN_ARGS','MAVEN_EXT_CLASS_PATH')),'Unexpected Java override')
    OUT.mkdir();CLASSES.mkdir();power('before')
    settings=subprocess.check_output(['/usr/bin/pmset','-g','custom'],text=True,timeout=15)
    (OUT/'power-settings.txt').write_text(settings)
    require({s.split()[1] for s in settings.split('AC Power:')[1].splitlines() if s.strip().startswith(('powermode ','lowpowermode ','highpowermode '))}=={'0'},'Expected Automatic AC')
    require(hashlib.sha256(AGENT.read_bytes()).hexdigest()=='37ae2f374ad77e85c59c6e5b46565226c3ac3cb460ac19de0bcb844ac2f43e33','Agent hash')
    for name in ('s14.tsv','expected.sha')+(('prefix.tsv','prefix.sha') if prefix else ()):
        (OUT/name).write_bytes((SRC/name).read_bytes())
    run([BIN/'javac','-encoding','UTF-8','-cp',AGENT,'-d',CLASSES,SRC/'H1Watch.java',SRC/'H1Replay.java',SRC/'H1Prefix.java',SRC/'PetClinicGate.java'],OUT/'compile.log')
    for kind,clazz in [('watch','H1Watch'),('gate','PetClinicGate')]:
        mf=OUT/(kind+'.mf');mf.write_text('Premain-Class: '+clazz+'\nCan-Retransform-Classes: true\n\n')
        run([BIN/'jar','cfm',OUT/(kind+'.jar'),mf,'-C',CLASSES,'.'],OUT/(kind+'-jar.log'))
    qualify=stage=='qualify'
    if qualify:
        run(['/bin/zsh',SRC/'mac_spring_petclinic_run.sh','D1'],OUT/'anchor.log',env=dict(os.environ,H1_WATCH_DIR=str(OUT)))
        require('PAIRED VALID D1' in (OUT/'anchor.log').read_text(),'Missing application anchor')
    state=OUT/'state.bin'
    try:
        run([BIN/'java','-cp',CP,'H1Replay','prepare',OUT,REPO,str(qualify).lower()],OUT/'prepare.log')
        cell('check','smoke');total=0
        if not qualify:
            for i,order in enumerate(orders,1):
                for a in order:
                    elapsed=cell('S'+str(i),a)
                    if i>1:total+=elapsed
                if i>1:
                    monitors=(['Tp','Dp'] if i%2 else ['Dp','Tp']) if prefix else ['Dp']
                    for a in monitors:cell('S'+str(i),a)
        recorder=pmc.instruments()
        for a in arms:
            cell('Q0' if qualify else 'D1',a,recorder)
        power('after')
        if not qualify:(DATA/'mac_spring_petclinic_results.csv').write_text(f'scenario_runtime,{total/1e9:.9f}\n')
        print('H1 COMPLETE '+stage,flush=True)
    finally:
        for temp in (state,OUT/'prefix.bin'):
            if temp.exists():temp.unlink()


if __name__=='__main__':main(sys.argv[1])
