"""Hosted disposable Linux peer/ACL fixture with actual distinct nonroot UIDs.
Run as root ONLY on a disposable hosted CI runner; no installed service or
system account is created. Fixed fixture numeric IDs used only by fork children.
"""
import importlib.util
import json
import sys
import os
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

if __name__=="__main__":
    unittest.main()
