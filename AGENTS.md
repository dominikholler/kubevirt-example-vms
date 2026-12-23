# AGENTS.md

How to create the Windows VMs in this repository (`vms/*-installer.yaml`) on an **OpenShift**
cluster with OpenShift Virtualization (`oc`, not generic Kubernetes), using Windows Server 2025 as
the example. Failure modes are in `docs/testing.md`.

## Prerequisites

- UEFI guests (Windows 11, Server 2016 and later) wait at `Press any key to boot from CD or DVD` for
  about 5 seconds ([background](https://learn.microsoft.com/en-us/archive/blogs/jhoward/hyper-v-generation-2-virtual-machines-part-9)).
  You send the key yourself, so do not ask the user. BIOS guests need no input.
- Cluster access: if you were given a kubeconfig, `export KUBECONFIG=/path/to/kubeconfig` once. Its
  current-context namespace may not exist, so always pass `-n $NS` to `oc get` and `virtctl`.
  Do not run `oc project`: it rewrites the user's kubeconfig and is not needed.
- To read screenshots, a text-only model needs OCR (`tesseract shot.png -`); multimodal models can
  view the PNG directly. Match OCR output by substring, never by whole lines: tesseract garbles
  edges (`Windows Setup [EMS Enabled]` came out as `'indows Setup [EMS Enabled] >|`).
- `virtctl`: use it if `which virtctl` finds it, else download it from the cluster (`-k` is for the
  cluster's self-signed certificate). A client/server version-mismatch warning is harmless.

```sh
mkdir -p /tmp/virtctl
URL=$(oc get consoleclidownloads virtctl-clidownloads-kubevirt-hyperconverged \
        -o jsonpath='{.spec.links[0].href}')      # Linux x86_64; other platforms: .spec.links[*]
(cd /tmp/virtctl && curl -skLO "$URL" && tar xzf virtctl.tar.gz)   # subshell: stay in the repo
export PATH=/tmp/virtctl:$PATH
```

## Check the cluster state

The manifest uses two namespaces: `openshift-virtualization-os-images` (shared ISO import) and
`default` (VM and golden-image DataSource). Look before you apply anything:

```sh
NS=default
oc get dv windows2k25-iso -n openshift-virtualization-os-images
oc get vm,vmi,dv,pvc -n $NS
```

- **VM `windows2k25-installer` exists**: do not re-apply or restart. If it is `Stopped` after
  having run, the install is done. Otherwise take a screenshot (see below) and continue from the
  matching step: UEFI menu = missed prompt, Boot Manager = send Enter,
  "Loading files"/"Installing" = wait.
- **PVCs `windows2k25-installer-*` without a VM, or `Terminating`**: leftovers of a deleted VM.
  They block the new disks, which have the same names. Wait until they are gone:
  `oc wait --for=delete pvc/windows2k25-installer-root-dv pvc/windows2k25-installer-iso -n $NS --timeout=5m`.
  Do not remove their finalizers.
- **ISO `windows2k25-iso`**: `Succeeded`, still importing, or missing selects the next step.

## Create the VM

Every object in the manifest names its namespace, so no `-n` is needed:

```sh
oc apply -f vms/windows2k25-installer.yaml
```

- **ISO exists** (`Succeeded`): the ISO objects are reported `unchanged`.
- **ISO is importing**: wait until it is `Succeeded`, then apply.
- **No ISO yet**: the apply also starts the import (~15 min; needs write access to
  `openshift-virtualization-os-images`). The VM is `Ready` only after it, so wait for
  `Succeeded` before the readiness wait below.
- **No access to those namespaces**: rewrite both into a namespace you own (the ISO is then
  imported there, not shared; the `sed` also rewrites the golden-image DataSource's PVC namespace):

```sh
NS=my-test
oc new-project $NS
sed -e "s/namespace: default$/namespace: $NS/" \
    -e "s/namespace: openshift-virtualization-os-images/namespace: $NS/" \
    vms/windows2k25-installer.yaml | oc apply -f -
```

The VM starts by itself once its disks are cloned from the ISO (~2 min; `runStrategy:
RerunOnFailure`). If it stays `Provisioning` with empty DataVolume phases, check
`oc get events -n $NS --sort-by=.lastTimestamp | tail`. Below, `NS` is the VM's namespace.

## Press the key

Run [`scripts/vnc-key.py`](scripts/vnc-key.py) (a small VNC client; needs `virtctl` on `PATH`) as
soon as the VM is `Ready` (its condition flips the moment the VMI is `Running`): the prompt lasts
only ~5 s, so tap immediately. `virtctl` itself cannot send keys.

```sh
VMI=windows2k25-installer
oc wait vm/$VMI -n $NS --for=condition=Ready --timeout=300s   # covers the ~2 min disk clone
python3 -I scripts/vnc-key.py $VMI $NS --count 40 --interval 0.7
virtctl vnc screenshot $VMI -n $NS -f /tmp/shot.png      # then view the PNG
```

Then read the screenshot and continue by what it shows (OCR substrings in brackets):

- **Windows Boot Manager** (black; [`Windows Boot Manager`, `Windows Setup`]; the CD booted): send
  one Enter, `python3 -I scripts/vnc-key.py $VMI $NS --key enter`. The screen then shows
  [`Loading files`].
- **UEFI setup menu** (grey; [`Select Language`, `Device Manager`, `Boot Manager`]) or
  [`No bootable option`]: the prompt was missed. Restart at once, do not wait, and tap again:
  `virtctl stop $VMI -n $NS --force --grace-period 0`, wait until the VMI is gone,
  `virtctl start $VMI -n $NS`. A VM stopped here but never started again is unfinished, not done.
- **Blank screen or only a cursor**: early boot or a reboot. Wait ~30 s and screenshot again.
- [`Loading files`] or [`Installing Windows`] with a percentage: the install is running, wait.

Run only one VNC client per VMI at a time (the script, or a `virtctl vnc` viewer): a new VNC
connection closes the previous one. Screenshots are safe at any time; they use libvirt, not VNC.
Other options: `--key space|enter|esc`, `--text 'abc'`, `--win-r`, `--cad`.

## Wait for the result

The install takes ~30 min: "Loading files..." → "Installing Windows Server NN%" → several
reboots → shutdown. Tool calls time out after 10 min, so wait in chunks below that (or in the
background), and screenshot between chunks: the `%` must rise. Unchanged across two chunks is
stuck — check events, do not restart the VM.

```sh
for i in $(seq 32); do [ "$(oc get vm windows2k25-installer -n $NS -o jsonpath='{.status.printableStatus}')" = Stopped ] && break; sleep 15; done
```

`printableStatus` goes Provisioning → Starting → Running (~30 min) → `Stopped`. `Stopped` after the
VMI has run means it is done (a Ready DataSource alone does not). Do not start it again. The golden
image is the DataSource `windows2k25-golden-image`; see `docs/cloning.md` and `templates/`. It has
no READY column, so check it with:

```sh
oc get datasource windows2k25-golden-image -n $NS -o jsonpath='{.status.conditions[?(@.type=="Ready")].status}{"\n"}'
```

## Clean up

Only clean up when told to, or for a test namespace you created (`oc delete ns $NS`). The golden
image is the VM's root disk: deleting the VM also deletes its DataVolumes and PVCs, and with them
the golden image. `virtctl` cannot delete anything; use `oc`:

```sh
oc delete vm windows2k25-installer -n $NS
oc delete configmap windows2k25-autounattend -n $NS
oc delete datasource windows2k25-golden-image -n $NS
```

Keep the shared ISO import in `openshift-virtualization-os-images`; it is slow to recreate.
