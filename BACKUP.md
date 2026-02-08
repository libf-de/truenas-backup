1. maybe stop docker containers & VMs
2. SSH into machine
3. Mount backup drive: `mkdir /tmp/backup && sudo mount -t ntfs3 /dev/sdb2 /tmp/backup && cd /tmp/backup`
4. Create ZFS structure/.system backup: `sudo python3 backup.py backup -s`
5. Create restic backup: `sudo restic --exclude /mnt/.ix-apps/docker -r /tmp/backup --verbose backup /mnt/nas-data /mnt/.ix-apps`