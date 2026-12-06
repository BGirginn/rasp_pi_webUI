import { Folder, HardDrive } from 'lucide-react';
import { formatBytes } from '../utils/format';

export function FileLocations({ disks, locations, busy, loading, onOpen, onMount }) {
    const drives = [...disks].sort((a, b) => Number(Boolean(b.system)) - Number(Boolean(a.system)));
    const folders = locations.filter(({ kind, path }) => kind !== 'volume' ||
        !drives.some(disk => disk.partitions?.some(volume => volume.mount_points?.includes(path))));

    return (
        <div className="file-locations" aria-label="This Pi locations">
            {loading && !drives.length && !folders.length && <p role="status">Loading locations…</p>}
            {drives.length > 0 && (
                <section aria-labelledby="file-drives-title">
                    <h3 id="file-drives-title">Drives</h3>
                    <div className="file-location-grid file-drive-grid">
                        {drives.map(disk => {
                            const name = disk.model || (disk.transport === 'mmc' ? 'SD card' : disk.name);
                            return (
                                <article className="file-drive" key={disk.device_path}>
                                    <header>
                                        <HardDrive aria-hidden="true" size={20} />
                                        <div>
                                            <h4>{name}</h4>
                                            <p>{disk.device_path} · {formatBytes(disk.size_bytes)}</p>
                                        </div>
                                        {disk.system && <span className="file-drive-system">System disk</span>}
                                    </header>
                                    {disk.partitions?.length ? (
                                        <ul>
                                            {disk.partitions.map(volume => {
                                                const location = locations.find(item => item.kind === 'volume' &&
                                                    item.fingerprint === disk.fingerprint && volume.mount_points?.includes(item.path));
                                                const locked = volume.filesystem?.startsWith('crypto_');
                                                let status = 'Unmounted';
                                                if (locked) status = 'Encrypted';
                                                else if (volume.mounted) {
                                                    status = volume.available_bytes == null ? 'Mounted' : `${formatBytes(volume.available_bytes)} free`;
                                                }
                                                const canMount = !disk.system && disk.transport === 'usb' && disk.removable &&
                                                    !disk.read_only && !volume.mounted && volume.filesystem && !locked;
                                                return (
                                                    <li key={volume.path}>
                                                        <div>
                                                            <strong>{volume.label || volume.name || volume.id}</strong>
                                                            <p>{volume.filesystem || 'Unformatted'} · {formatBytes(volume.size_bytes)}</p>
                                                            <p>
                                                                {status}
                                                                {(disk.read_only || volume.read_only) && ' · Read-only'}
                                                            </p>
                                                        </div>
                                                        {location && (
                                                            <button className="control-button" disabled={busy} onClick={() => onOpen(location.path)}>
                                                                Open
                                                            </button>
                                                        )}
                                                        {canMount && (
                                                            <button className="control-button" disabled={busy} onClick={() => onMount(disk, volume)}>
                                                                Mount
                                                            </button>
                                                        )}
                                                    </li>
                                                );
                                            })}
                                        </ul>
                                    ) : <p>No partitions detected</p>}
                                </article>
                            );
                        })}
                    </div>
                </section>
            )}
            {folders.length > 0 && (
                <section aria-labelledby="file-folders-title">
                    <h3 id="file-folders-title">Folders</h3>
                    <div className="file-location-grid">
                        {folders.map(folder => (
                            <button className="file-location-folder" key={folder.path} disabled={busy} onClick={() => onOpen(folder.path)}>
                                <Folder aria-hidden="true" size={18} />
                                <span><strong>{folder.label}</strong><small>{folder.path}</small></span>
                            </button>
                        ))}
                    </div>
                </section>
            )}
        </div>
    );
}
