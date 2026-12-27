"""Hosted disposable Linux peer/ACL fixture with actual distinct nonroot UIDs.
Run as root ONLY on a disposable hosted CI runner; no installed service or
system account is created. Fixed fixture numeric IDs used only by fork children.
"""
import importlib.util
import http.client
import shutil
import subprocess
import json
import sys
import os
import pwd
import grp
from pathlib import Path
import secrets
import select
import signal
import socket
import tempfile
import time
import unittest

import server
from test_backend import profile_payload, graphics_payload


def _disposable_port():
    with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1",0))
        return probe.getsockname()[1]


def _backend_environment(data, port):
    return {"PATH":"/usr/bin:/bin","LANG":"C","CAFELAUNCHER_DATA_DIR":str(data),
            "CAFELAUNCHER_PORT":str(port),"CAFELAUNCHER_BIND":"127.0.0.1",
            "CAFELAUNCHER_SYNC_TOKEN":"fixture-sync-"+"s"*40,
            "CAFELAUNCHER_PUBLISH_TOKEN":"fixture-publish-"+"p"*40}


def _http_status(port,path):
    connection=http.client.HTTPConnection("127.0.0.1",port,timeout=.5)
    try:
        connection.request("GET",path,headers={"Host":"fixture.invalid"})
        response=connection.getresponse();response.read();return response.status
    finally:
        connection.close()


def _wait_health(process, port):
    deadline=time.monotonic()+8
    while time.monotonic()<deadline:
        if process.poll() is not None:
            raise AssertionError("disposable backend exited before health")
        try:
            if _http_status(port,"/v1/health")==200:return
        except (OSError,http.client.HTTPException):pass
        time.sleep(.05)
    raise AssertionError("disposable backend health timeout")


class BackendSigtermReview(unittest.TestCase):
    def test_plain_backend_subprocess_sigterm(self):
        with tempfile.TemporaryDirectory(prefix="cafe-backend-term-") as root:
            port=_disposable_port()
            process=subprocess.Popen([sys.executable,"-B",str(Path(server.__file__).resolve())],
                env=_backend_environment(root,port),stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            try:
                _wait_health(process,port)
                process.terminate()
                self.assertEqual(process.wait(timeout=6),0)
            finally:
                if process.poll() is None:process.kill();process.wait(timeout=3)


@unittest.skipUnless(hasattr(os,"geteuid") and os.geteuid()==0 and hasattr(socket,"SO_PEERCRED"),
                     "Requires disposable Linux root runner to fork distinct nonroot UIDs")
class ProfileAdminSocketReview(unittest.TestCase):
    backend_uid, admin_uid, wrong_uid, outsider_uid, group = 21001,21002,21003,21004,21005

    def client(self, uid, gid, path, data, *, strict_module=None):
        read_fd,write_fd=os.pipe()
        pid=os.fork()
        if pid==0:
            os.close(read_fd)
            try:
                os.setgroups([gid]);os.setgid(gid);os.setuid(uid)
                if strict_module is not None:
                    # Actual private client implementation, in a separate real
                    # nonroot process, with exact validated backend peer UID.
                    strict_module.PROFILE_ADMIN_ROOT=str(path.parent)
                    strict_module.PROFILE_ADMIN_SOCKET=str(path)
                    client=strict_module.ProfileAdmin("https://fixture.invalid",self.backend_uid)
                    request=json.loads(data)
                    op=request.pop("op")
                    result=json.dumps({"ok":True,"data":client.request(op,**request)}).encode()+b"\n"
                else:
                    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as conn:
                        conn.settimeout(4)
                        conn.connect(str(path))
                        conn.sendall(data);conn.shutdown(socket.SHUT_WR)
                        chunks=[]
                        while True:
                            chunk=conn.recv(65536)
                            if not chunk:break
                            chunks.append(chunk)
                        result=b"".join(chunks)
                if result:
                    os.write(write_fd,result)
            except (OSError,ValueError,TypeError):
                pass
            finally:
                os.close(write_fd)
                os._exit(0)
        os.close(write_fd)
        chunks=[]
        try:
            while True:
                self.assertTrue(select.select([read_fd],[],[],6)[0],"disposable admin client timeout")
                part=os.read(read_fd,65536)
                if not part:break
                chunks.append(part)
        finally:
            os.close(read_fd)
            os.waitpid(pid,0)
        wire=b"".join(chunks)
        return json.loads(wire) if wire else None

    def test_real_peer_acl_and_admin_transaction(self):
        module_path=Path(__file__).resolve().parent/"home-remote"/"dashboard.py"
        spec=importlib.util.spec_from_file_location("hosted_profile_admin_client",module_path)
        strict_module=importlib.util.module_from_spec(spec)
        sys.modules[spec.name]=strict_module
        spec.loader.exec_module(strict_module)
        self.addCleanup(sys.modules.pop,spec.name,None)
        with tempfile.TemporaryDirectory(prefix="cafe-ipc-") as root:
            directory=Path(root)
            os.chmod(directory,0o755)
            data=directory/"data";data.mkdir();os.chown(data,self.backend_uid,self.group);os.chmod(data,0o700)
            runtime=directory/"runtime";runtime.mkdir();os.chown(runtime,self.backend_uid,self.group);os.chmod(runtime,0o750)
            path=runtime/"admin.sock"
            read_fd,write_fd=os.pipe()
            pid=os.fork()
            if pid==0:
                os.close(read_fd)
                try:
                    os.setgroups([self.group]);os.setgid(self.group);os.setuid(self.backend_uid)
                    os.environ.update({"CAFELAUNCHER_DATA_DIR":str(data),"CAFELAUNCHER_EDITOR_ENABLED":"1","CAFELAUNCHER_EDITOR_AUTH_MODE":"profile-password-v1","CAFELAUNCHER_EDITOR_ORIGIN":"https://fixture.invalid"})
                    server._initialize()
                    with server._connect() as db:
                        db.execute("INSERT INTO profile_revisions(profile_name,revision,created_utc,profile_json,graphics_json,cfg_text) VALUES ('FabMode',1,?,?,?,?)",(server._utc_now(),json.dumps(profile_payload()),json.dumps(graphics_payload()),'sensitivity "1.2"\n'))
                    admin=server.ProfileAdminSocket(path,self.admin_uid,self.group)
                    os.write(write_fd,b"1");os.close(write_fd)
                    admin.serve()
                except BaseException:
                    try:os.write(write_fd,b"0")
                    except OSError:pass
                finally:
                    os._exit(0)
            os.close(write_fd)
            try:
                self.assertTrue(select.select([read_fd],[],[],10)[0],"disposable backend startup timeout")
                self.assertEqual(os.read(read_fd,1),b"1","nonroot socket startup failed")
                self.assertEqual(path.stat().st_uid,self.backend_uid)
                self.assertEqual(path.stat().st_gid,self.group)
                self.assertEqual(path.stat().st_mode & 0o777,0o660)
                def call(request,uid=None,gid=None):
                    return self.client(uid or self.admin_uid,gid or self.group,path,json.dumps(request,separators=(",",":")).encode()+b"\n")
                self.assertIsNone(call({"op":"list"},uid=self.wrong_uid),"wrong UID in allowed group must be refused")
                self.assertIsNone(call({"op":"list"},uid=self.outsider_uid,gid=self.outsider_uid),"wrong group must be denied by socket ACL")
                listing=call({"op":"list"})
                self.assertTrue(listing["ok"])
                self.assertEqual(set(item["name"] for item in listing["data"]["profiles"]),set(server.PROFILE_CFG_FILES))
                self.assertEqual(call({"op":"list","unexpected":123})["error"],"invalid_request")
                self.assertEqual(self.client(self.admin_uid,self.group,path,b'{"op":"list","op":"save"}\n')["error"],"invalid_request")
                for value in (b"NaN",b"Infinity",b"-Infinity"):
                    self.assertEqual(self.client(self.admin_uid,self.group,path,b'{"op":"list","unexpected":'+value+b'}\n')["error"],"invalid_request")
                current=call({"op":"get","profileName":"FabMode"})["data"]
                request={"op":"save","profileName":"FabMode","requestId":secrets.token_urlsafe(32),"expectedRevision":1,"baseDigest":current["baseDigest"],"profile":{**current["profile"],"PointerSpeed":11},"graphics":current["graphics"],"cfg":current["cfg"]}
                receipt=call(request)
                self.assertTrue(receipt["ok"])
                self.assertEqual(receipt["data"]["revision"],2)
                self.assertEqual(call(request),receipt)
                self.assertEqual(call({**request,"profileName":"OliMode"})["error"],"already_used")
                issue={"op":"issue-reset","profileName":"FabMode","requestId":secrets.token_urlsafe(32)}
                result=call(issue)
                self.assertTrue(result["ok"])
                self.assertTrue(result["data"]["resetUrl"].startswith("https://fixture.invalid/profile-reset#"))
                self.assertEqual(call(issue)["error"],"already_used")
                cancel={"op":"cancel-reset","profileName":"FabMode","requestId":secrets.token_urlsafe(32)}
                self.assertTrue(call(cancel)["data"]["revoked"])
                self.assertEqual(call(cancel),call(cancel))
                # The same actual socket, now with the independently reviewed
                # strict client parser and reverse peer check in the admin child.
                def exact(request):
                    return self.client(self.admin_uid,self.group,path,json.dumps(request,separators=(",",":")).encode()+b"\n",strict_module=strict_module)
                self.assertTrue(exact({"op":"list"})["ok"])
                current=exact({"op":"get","profileName":"FabMode"})["data"]
                strict_save={"op":"save","profileName":"FabMode","requestId":secrets.token_urlsafe(32),"expectedRevision":current["revision"],"baseDigest":current["baseDigest"],"profile":{**current["profile"],"PointerSpeed":12},"graphics":current["graphics"],"cfg":current["cfg"]}
                strict_receipt=exact(strict_save)
                self.assertEqual(strict_receipt["data"]["revision"],3)
                self.assertEqual(exact(strict_save),strict_receipt)
                strict_issue={"op":"issue-reset","profileName":"FabMode","requestId":secrets.token_urlsafe(32)}
                self.assertTrue(exact(strict_issue)["data"]["resetUrl"].startswith("https://fixture.invalid/profile-reset#"))
                self.assertTrue(exact({"op":"cancel-reset","profileName":"FabMode","requestId":secrets.token_urlsafe(32)})["data"]["revoked"])
            finally:
                os.close(read_fd)
                os.kill(pid,signal.SIGTERM)
                os.waitpid(pid,0)

    def test_dedicated_system_service_preserves_host_peer_mapping(self):
        """Actual system-managed sandbox, no installed units or production paths.

        Preserve PrivateTmp/NoNewPrivileges and exact UID validation. A private
        user namespace that cannot represent backend UID must fail closed.
        """
        self.assertTrue(shutil.which("systemd-run"), "hosted systemd fixture required")
        self.assertTrue(shutil.which("setfacl"), "hosted named ACL fixture required")
        # systemd resolves real NSS users/groups before executing a unit. Use
        # existing hosted runner and nobody identities; do not install accounts.
        admin_account=pwd.getpwnam(os.environ["SUDO_USER"])
        wrong_account=pwd.getpwnam("nobody")
        self.assertGreater(admin_account.pw_uid,0)
        self.assertGreater(wrong_account.pw_uid,0)
        self.assertEqual(len({admin_account.pw_uid,wrong_account.pw_uid,self.backend_uid}),3)
        with tempfile.TemporaryDirectory(prefix="cafe-profile-admin-systemd-",dir="/run") as root:
            directory=Path(root);os.chmod(directory,0o755)
            data=directory/"data";data.mkdir();os.chown(data,self.backend_uid,self.group);os.chmod(data,0o700)
            runtime=directory/"runtime";runtime.mkdir();os.chown(runtime,self.backend_uid,self.group);os.chmod(runtime,0o750)
            source=directory/"source";source.mkdir();os.chmod(source,0o755)
            shutil.copyfile(Path(__file__).resolve().parent/"home-remote"/"dashboard.py",source/"dashboard.py")
            os.chmod(source/"dashboard.py",0o644)
            path=runtime/"admin.sock"
            # Named ACL rather than shared account membership, as production.
            subprocess.run(["setfacl","-m",f"u:{admin_account.pw_uid}:--x,u:{wrong_account.pw_uid}:--x",str(runtime)],check=True)
            read_fd,write_fd=os.pipe()
            pid=os.fork()
            if pid==0:
                os.close(read_fd)
                try:
                    os.setgroups([self.group]);os.setgid(self.group);os.setuid(self.backend_uid)
                    os.environ.update({"CAFELAUNCHER_DATA_DIR":str(data),"CAFELAUNCHER_EDITOR_ENABLED":"1",
                                       "CAFELAUNCHER_EDITOR_AUTH_MODE":"profile-password-v1","CAFELAUNCHER_EDITOR_ORIGIN":"https://fixture.invalid"})
                    server._initialize()
                    admin=server.ProfileAdminSocket(path,admin_account.pw_uid,self.group)
                    os.write(write_fd,b"1");os.close(write_fd)
                    admin.serve()
                except BaseException:
                    try:os.write(write_fd,b"0")
                    except OSError:pass
                finally:os._exit(0)
            os.close(write_fd)
            units=[]
            try:
                self.assertTrue(select.select([read_fd],[],[],10)[0],"disposable backend startup timeout")
                self.assertEqual(os.read(read_fd,1),b"1")
                subprocess.run(["setfacl","-m",f"u:{admin_account.pw_uid}:rw-,u:{wrong_account.pw_uid}:rw-",str(path)],check=True)
                probe=source/"probe.py"
                probe.write_text("""import importlib.util,os,sys
from pathlib import Path
spec=importlib.util.spec_from_file_location('strict_client',Path(__file__).with_name('dashboard.py'))
m=importlib.util.module_from_spec(spec);sys.modules[spec.name]=m;spec.loader.exec_module(m)
m.PROFILE_ADMIN_SOCKET=sys.argv[1];m.PROFILE_ADMIN_ROOT=str(Path(sys.argv[1]).parent)
expected_uid=int(sys.argv[2]);expected_peer=int(sys.argv[3]);expected=sys.argv[4]
assert os.geteuid()==expected_uid and os.geteuid()!=0
try:
 result=m.ProfileAdmin('https://fixture.invalid',expected_peer).request('list')
 assert expected=='allowed' and len(result['profiles'])==6
except m.ProfileAdminFailure as exc:
 assert (expected=='wrong-uid-refused' and exc.category in {'socket-send','socket-read','response-framing'}) or (expected!='allowed' and exc.category==expected)
print('PASS dedicated peer fixture')
""")
                os.chmod(probe,0o644)
                def check(account, private_users, expected):
                    uid=account.pw_uid
                    group=grp.getgrgid(account.pw_gid).gr_name
                    unit="cafe-profile-admin-fixture-"+secrets.token_hex(8);units.append(unit)
                    args=["systemd-run","--quiet","--wait","--pipe","--collect","--unit",unit,
                          f"--property=User={account.pw_name}",f"--property=Group={group}",
                          "--property=PrivateTmp=yes","--property=NoNewPrivileges=yes",
                          f"--property=PrivateUsers={private_users}","--property=ProtectSystem=strict","--property=ProtectHome=yes",
                          sys.executable,"-I","-B",str(probe),str(path),str(uid),str(self.backend_uid),expected]
                    result=subprocess.run(args,capture_output=True,text=True,timeout=20)
                    self.assertEqual(result.returncode,0,f"dedicated systemd fixture failed: {expected}")
                    self.assertIn("PASS dedicated peer fixture",result.stdout)
                check(admin_account,"no","allowed")
                check(admin_account,"yes","endpoint-permissions")
                check(wrong_account,"no","wrong-uid-refused")
            finally:
                for unit in units:
                    subprocess.run(["systemctl","stop",unit],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=8)
                os.close(read_fd);os.kill(pid,signal.SIGTERM);os.waitpid(pid,0)

    def test_main_sigterm_owned_socket_cleanup_restart_and_existing_socket_refusal(self):
        with tempfile.TemporaryDirectory(prefix="cafe-main-term-") as root:
            directory=Path(root);os.chmod(directory,0o755)
            data=directory/"data";data.mkdir();os.chown(data,self.backend_uid,self.group);os.chmod(data,0o700)
            runtime=directory/"runtime";runtime.mkdir();os.chown(runtime,self.backend_uid,self.group);os.chmod(runtime,0o750)
            source=directory/"source";source.mkdir();os.chmod(source,0o755)
            for filename in ("server.py","validation.py","error_reports.py"):
                shutil.copyfile(Path(server.__file__).resolve().parent/filename,source/filename)
                os.chmod(source/filename,0o644)
            (source/"web").mkdir();os.chmod(source/"web",0o755)
            shutil.copyfile(Path(server.__file__).resolve().parent/"web"/"editor.html",source/"web"/"editor.html")
            os.chmod(source/"web"/"editor.html",0o644)
            path=runtime/"admin.sock"
            def launch():
                port=_disposable_port()
                env=_backend_environment(data,port)
                env.update({"CAFELAUNCHER_EDITOR_ENABLED":"1","CAFELAUNCHER_EDITOR_AUTH_MODE":"profile-password-v1",
                    "CAFELAUNCHER_EDITOR_ORIGIN":"https://fixture.invalid","CAFELAUNCHER_EDITOR_ADMIN_ENABLED":"1",
                    "CAFELAUNCHER_EDITOR_ADMIN_UID":str(self.admin_uid),"CAFELAUNCHER_EDITOR_ADMIN_GID":str(self.group)})
                # The subprocess uses the exact main() and socket class. Only
                # its disposable fixture path is replaced in memory; production
                # startup has no alternate path/config override.
                code="import sys; from pathlib import Path; import server; server.PROFILE_ADMIN_SOCKET_PATH=Path(sys.argv[1]); server.main()"
                process=subprocess.Popen([sys.executable,"-B","-c",code,str(path)],cwd=source,env=env,
                    user=self.backend_uid,group=self.group,extra_groups=[self.group],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
                try:
                    _wait_health(process,port)
                    return process,port
                except BaseException:
                    if process.poll() is None:process.kill();process.wait(timeout=3)
                    raise
            # Actual service-shaped nonroot process with the owned node removed
            # on ordinary SIGTERM; prove restart recreates the bridge without
            # deleting anything from an earlier process at startup.
            for _ in range(2):
                process,port=launch()
                try:
                    self.assertEqual(_http_status(port,"/editor"),200)
                    self.assertTrue(self.client(self.admin_uid,self.group,path,b'{"op":"list"}\n')["ok"])
                    self.assertEqual(path.stat().st_uid,self.backend_uid)
                    process.terminate();self.assertEqual(process.wait(timeout=7),0)
                    self.assertFalse(path.exists())
                finally:
                    if process.poll() is None:process.kill();process.wait(timeout=3)
            # A stale/foreign node, even one bearing expected UID/GID, is not
            # owned by this process. Never silently remove it on startup/exit.
            with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as other:
                other.bind(str(path));os.chown(path,self.backend_uid,self.group);os.chmod(path,0o660)
                inode=path.lstat().st_ino
                process,port=launch()
                try:
                    self.assertEqual(_http_status(port,"/editor"),404)
                    self.assertEqual(path.lstat().st_ino,inode)
                    process.terminate();self.assertEqual(process.wait(timeout=7),0)
                    self.assertEqual(path.lstat().st_ino,inode)
                finally:
                    if process.poll() is None:process.kill();process.wait(timeout=3)


if __name__=="__main__":
    unittest.main()
