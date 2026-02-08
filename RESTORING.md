1. Create config backup in TrueNAS GUI
2. Remove old broken dataset, create new on e with same name
3. SSH into machine
4. Stop middlewared: `sudo systemctl stop middlewared`
5. Stop docker: `sudo systemctl stop docker`
6. Stop services accessing .system: `sudo systemctl stop netdata nfsdcld rpc-statd smbd winbindd nmbd`
7. Unmount .system volume: `sudo umount /var/db/system/*`
8. Mount backup drive: `mkdir /tmp/backup && sudo mount -t ntfs3 /dev/sdb2 /tmp/backup && cd /tmp/backup`
9. Restore ZFS backup: `sudo python3 backup.py restore -s backup-system.zfs.zst`
10. Restore restic backup: `sudo restic -r /tmp/backup/mininas restore latest --target /`