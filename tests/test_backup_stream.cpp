#include "BackupStream.h"
#include <cassert>
#include <algorithm>
#include <array>
#include <vector>
#include <openssl/sha.h>
using flash_backup::StreamResult;
struct Hash {
    SHA256_CTX ctx;
    Hash(){assert(SHA256_Init(&ctx)==1);}
    bool update(const uint8_t* p,size_t n){return SHA256_Update(&ctx,p,n)==1;}
    bool finish(uint8_t* p){return SHA256_Final(p,&ctx)==1;}
};
int main(){
    using flash_backup::validRange;
    static_assert(validRange(0x1000000,0,0x1000000));
    static_assert(validRange(0x1000000,0x9000,0x5000));
    static_assert(!validRange(0x1000000,0xffffff,2));
    static_assert(!validRange(0x1000000,0xffffffff,4));
    static_assert(!validRange(0x1000000,0,0));
    enum Fault { NONE, SOURCE, WRITE, SEAL, READBACK, CORRUPT };
    std::vector<uint8_t> source(8195);
    for(size_t i=0;i<source.size();i++)source[i]=i%251;
    for(Fault fault:{NONE,SOURCE,WRITE,SEAL,READBACK,CORRUPT}){
        std::vector<uint8_t> sink;
        size_t readPos=0;
        bool sealed=false;
        unsigned verifyCallbacks=0;
        uint8_t buffer[4096],digest[32],expected[32];
        Hash a,b;
        auto r=flash_backup::copyVerified(source.size(),buffer,sizeof(buffer),
          [&](size_t p,uint8_t* out,size_t n){assert(p+n<=source.size());if(fault==SOURCE&&p>0)return false;std::copy_n(source.data()+p,n,out);return true;},
          [&](const uint8_t* p,size_t n){assert(!sealed);if(fault==WRITE&&sink.size()>0)return false;sink.insert(sink.end(),p,p+n);return true;},
          [&](){if(fault==SEAL)return false;sealed=true;if(fault==CORRUPT)sink.back()^=1;return true;},
          [&](uint8_t* out,size_t n){assert(sealed);if(fault==READBACK&&readPos>0)return false;assert(readPos+n<=sink.size());std::copy_n(sink.data()+readPos,n,out);readPos+=n;return true;},
          a,b,digest,[&](size_t done,size_t total,bool verify){assert(done<=total);if(verify){assert(sealed);++verifyCallbacks;}});
        if(fault==NONE){
            SHA256(source.data(),source.size(),expected);
            assert(r==StreamResult::OK&&sink==source&&verifyCallbacks==3);
            assert(std::equal(digest,digest+32,expected));
        }else{
            StreamResult want=StreamResult::BAD_RANGE;
            switch(fault){
                case SOURCE:want=StreamResult::SOURCE;break;
                case WRITE:want=StreamResult::WRITE;break;
                case SEAL:want=StreamResult::SEAL;break;
                case READBACK:want=StreamResult::READBACK;break;
                case CORRUPT:want=StreamResult::MISMATCH;break;
                default:break;
            }
            assert(r==want);
        }
    }
}
