# Pi Control Panel için Rust ve performans değerlendirmesi

**Karar önerisi.** Dosya yönetimi ve Git geliştirmelerine React, FastAPI ve Python agent ile devam edelim. İlk performans yatırımı uzun dosya işlemlerini HTTP isteklerinden ayırmak ve Pi üzerinde ölçmek olmalı. Rust için en düşük maliyetli deneme, profil sonuçlarında maliyeti tek başına görülebilen bir agent işini aynı girdilerle bağımsız bir ARM ikilisi olarak çalıştırmak.

## Bu projede zamanı ne tüketiyor?

| Akış | Kaynaktaki iş | Kullanıcı açısından ölçü |
|---|---|---|
| Devices ve Files | Agent Linux blok aygıtlarını ve bağlı bölümleri sorguluyor. Gezgin dizin girdilerini okuyor. Soğuk SD kart, çok sayıda küçük dosya ve tekrar edilen keşif, yanıt süresine eklenebilir. | Üç USB ile ilk görünüm ve klasör açılışının p95 süresi, bir gezinmede çağrılan sistem komutu sayısı |
| Git | Durum, karşılaştırma, geçmiş ve sıkıştırma işini Git yürütüyor. Uzak depoda SSH, ağ ve sağlayıcı gecikmesi devreye giriyor. | Yerel status/diff süresini fetch/push ağ süresinden ayrı ölçmek |
| Snapshots | Dizin tarama, tar/gzip üretimi, SHA-256 ve SQLite kaydı var. Geri yükleme sırasında staging, eski çalışma ağacı ve korunacak yerel dosyalar için geçici kapasite gerekiyor. | Arşiv süresi, boş alanın en düşük değeri, eşzamanlı HTTP p95 ve olay döngüsü gecikmesi |
| Telemetri | Agent ölçümleri topluyor ve SQLite'a yazıyor. API son değerleri SSE ile dağıtıyor. Varsayılan agent yapılandırmasında keşif ve telemetri aralığı 30 saniye. | Boşta CPU ve bellek, günlük yazılan bayt, örnek kayıpları, SSE kopmaları |
| Dosya aktarımı | HTTP aktarımında dosya sistemi, ağ ve tarayıcının indirmeyi nasıl tuttuğu ayrı maliyetler. Büyük bir dosya tarayıcıda Blob olarak biriktirilirse bellek ihtiyacı dosya boyutuyla artabiliyor. | Pi ve tarayıcı belleği ayrı ayrı, ilk bayta kadar süre, MiB/s, kesinti sonrası sonuç |

## Yerel ölçüm

Aynı macOS arm64 makinesinde, Python 3.12 ile, RAM içi SQLite ve geçici yerel dizin kullandım. Veriler sabit tohumla üretilen 256 adet 64 KiB dosyadan oluştu. Toplam girdi 16 MiB. Aynı veri üzerinde başlangıç sürümü ile bu geliştirmedeki snapshot uygulamasını dört kez, sırayı değiştirerek çalıştırdım. Aynı asyncio döngüsünde 10 ms'lik zamanlayıcının beklenen süresini ne kadar aştığını ölçtüm.

| Her yaklaşım için dört çalıştırma | Başlangıç sürümü, ce9c303 | Snapshot işlemi arka plan iş parçacığında |
|---|---:|---:|
| Arşivleme süresi, min–maks | 313–367 ms | 326–462 ms |
| Her çalıştırmanın en büyük zamanlayıcı gecikmesi, min–maks | 302,8–357,1 ms | 1,1–2,6 ms |

Bu deneyde kullanıcıya dönük kazanç, arşivleme sürerken API döngüsünün başka işler yapabilmesi. Arşivin tamamlanma süresinde hızlanma gözlenmedi. Zamanlayıcı gecikmesi HTTP p95 ölçümü değildir. Dört kısa yerel çalışma, Pi üzerindeki disk, termal yük ve eşzamanlı istek davranışı için tahmin üretmeye yetmez.

## Dört teknoloji seçeneği

| Seçenek | Kazanç nerede ortaya çıkabilir? | Maliyet ve geri dönüş |
|---|---|---|
| Python'u iyileştir | Ortak envanter, sayfalı dizin listeleme, uzun işleri kuyruklama ve akışlı indirme için dil geçişi gerekmez. Mevcut pytest ve Vitest senaryoları doğrudan kullanılabilir. | Düşük geçiş maliyeti. Tek iş parçacığında CPU kullanan Python kodu ve Python çalışma zamanı belleği devam eder. Değişiklikler özellik bazında geri alınabilir. |
| Tek Rust bileşeni | Ölçülmüş bir CPU darboğazında tahsisleri azaltmak veya kaynak tüketimi öngörülebilir bir yardımcı süreç çalıştırmak mümkün. | İkinci araç zinciri, ARM derlemesi ve veri aktarımı eklenir. Aynı JSON girdisi/çıktısı ile karşılaştırma ve eski yolu seçen bir ayar, denemeyi geri alınabilir kılar. Küçük bir hesaplama işinde süreç başlatma maliyeti kazancı silebilir. |
| Agent'ı Rust'a taşı | Sürekli çalışan süreçte bellek ve CPU maliyetleri düşebilir. Rust'ın sahiplik ve ödünç alma kuralları bazı bellek ve eşzamanlılık hatalarını derleme sırasında yakalar. | D-Bus, systemd, MQTT, Bluetooth, Docker, SQLite, iş iptali ve aygıt çıkarma davranışı yeniden doğrulanır. Yanlış diski seçme gibi bir iş kuralı hatasını tip sistemi tek başına çözmez. Unix soketinin protokolü sabit tutularak eski agent'a geri dönülebilir. |
| API ve agent'ı Rust'a taşı | Ortak bir backend araç zinciri ve yerel ikililer elde edilir. Frontend React kalabilir. | En yüksek geçiş maliyeti. JWT, refresh cookie, SSE, PTY, SQLite geçişleri, yedekler ve yetkiler birlikte uyumlu tutulmalı. Mevcut ölçüm bu yatırımı haklı çıkarmıyor. |

64 bit Raspberry Pi OS için ilgili hedef `aarch64-unknown-linux-gnu`. 32 bit sistemlerde hedef üçlüsü, işlemci nesli, işletim sistemi ABI'si ve en eski desteklenen glibc ayrıca sınanmalı. Tek bir Rust ikilisi sistemde Git, SSH, blok aygıt araçları veya D-Bus ihtiyacını ortadan kaldırmaz. Derlemeyi CI'da yapıp artefaktı Pi'de test etmek, küçük cihazın geliştirme zamanını derlemeye harcamayı önler. Python içinden dar bir Rust fonksiyonu çağırmak gerekirse PyO3 de mümkün, fakat Python sürümüyle uyumlu paketleme ve hata ayıklama işini ekler. [Rust hedef desteği](https://doc.rust-lang.org/rustc/platform-support.html) · [Rust sahiplik modeli](https://doc.rust-lang.org/book/ch04-01-what-is-ownership.html) · [PyO3](https://pyo3.rs/)

## Pi ölçüm planı

Belgelenen Pi adresine SSH bağlantısında kullanıcı doğrulaması reddedildi. Aşağıdaki donanım deneyleri için bu sürümde ölçüm yok. Karşılaştırmada aynı Pi modeli, OS mimarisi, diskler, güç modu, sıcaklık, yazılım sürümü ve veri seti kaydedilmeli.

| Senaryo | Uygulama | Kaydedilecek sonuç |
|---|---|---|
| Boşta çalışma | Panel servisleri açıkken 10 dakika izle. Aynı durumda üç USB bağlıyken tekrarla. | Servis başına RSS ve CPU zamanı farkı, örnek sayısı |
| Disk keşfi ve dizin | Bir SD ve üç USB ile Devices ve Files aç. 10 bin girdili bir test dizinini ilk açılış ve sonraki açılışlarda toplam 30 kez listele. | Fiziksel ve mantıksal aygıt sayıları, tarama süresi, API p50 ve p95 |
| Dosya aktarımı | Geçici veri biriminde yeterli alanı doğrulayıp 256 MiB test dosyasını yükle ve indir. Sağlamasını karşılaştır. | MiB/s, Pi ve tarayıcı tepe belleği, hata/iptal sonucu |
| Snapshot altında panel | Ayrı test projesinde arşiv alırken saniyede beş kez sağlık ve kimliği doğrulanmış hafif bir okuma isteği gönder. Boşta aynı isteklerle karşılaştır. | API p95, HTTP hataları, arşiv süresi, boş alan, servis CPU ve bellek |
| Git | Aynı geçici depoda durum/diff ve yerel bare uzak depo ile fetch/push ölç. Ardından gerçek ağ üzerinden yalnız okuma dene. | Komut süreleri, üç denemenin yayılımı, ağ etkisi |

Linux'ta servis PID'si için `systemctl show -p MainPID`, süreç belleği için `/proc/<pid>/status` içindeki VmRSS, CPU için örnekleme aralığındaki süreç CPU zamanı farkı kullanılabilir. Systemd cgroup belleği ile tek süreç RSS'si ayrı kaydedilmeli. API ölçümünde istemciyi sabit tutup dakikası ve uç noktası aynı senaryolar kıyaslanmalı. Yazma deneyleri geçici test ortamında yürütülmeli.

## Öncelikli geliştirmeler

| Öncelik | Değişiklik ve maliyet | Kabul ölçütü |
|---|---|---|
| 1 | Snapshot sıkıştırma ve geri yüklemeyi API döngüsünden çıkar. Bu sürümde uygulandı. Sonraki adım, işin sürmesi ve boş alan kontrolü için kalıcı job desteği. Orta maliyet. | Git geçmişi ve dışlanan dosyalar korunur. Pi'de eşzamanlı API p95 değeri ölçülür. Yer darlığında mevcut proje açılabilir kalır. |
| 2 | Dosya boyutuyla büyüyen tarayıcı belleğini ölç. Büyük indirmelerde tarayıcının yerleşik akışına uygun, rol ve birim kontrolünü koruyan kısa ömürlü indirme yöntemini değerlendir. Orta maliyet. | Dosya sağlaması eşleşir. 256 MiB indirme, tarayıcıda aynı büyüklükte kalıcı tampon gerektirmez. |
| 3 | Salt okunur disk görünümünde tarama sıklığını ölç. Görünüm yenilemelerini birleştir, yazmadan önce fiziksel birim doğrulamasını taze tut. Düşük–orta maliyet. | Aygıt çıkarılıp yerine başkası takıldığında eski istek yazamaz. Devices ve Files aynı envanteri gösterir. |
| 4 | Kurulum ve güncelleme yollarında Python, Git, SSH ve frontend artefaktı için aynı kabul testini çalıştır. Orta maliyet. | Temiz kurulum ve önceki sürümden yükseltme sonrasında yerel giriş, Git ve disk gezintisi geçer. Eski sürüme dönüşte mevcut kullanıcı verileri korunur. |
| 5 | Profillemede öne çıkan tek bir bileşeni Rust ile karşılaştır. Orta–yüksek maliyet. | Önceden seçilen kullanıcı metriğinde tekrar edilebilir kazanım, aynı hata davranışı ve geri dönüş testi. Sonuç belirsizse Python uygulaması korunur. |
